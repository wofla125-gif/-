"""Compare an external research lead with transient, independently read sources.

Direct downloads use a bounded Seoul Gazette path. Source matches do not
establish parcel applicability, legal priority, or current amendment status.
Only candidates produced locally by the official-source collectors belong here.
"""
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import re
import time
from urllib.parse import parse_qsl, unquote_plus, urlsplit, urlunsplit

LOCAL_SOURCE_MATCH = 'LOCAL_SOURCE_MATCH'
SOURCE_REVIEW_REQUIRED = 'SOURCE_REVIEW_REQUIRED'
_UNITS = {'height_m': 'm', 'max_floors': 'storeys'}
_AMBIGUOUS = re.compile(
    r'해발|표고|기준고|평균|기정|당초|종전|변경\s*전|변경전|'
    r'→|⇒|->|(?:^|[^a-z])(?:altitude|average|avg|previous|existing|replacement|MSL|EL)(?:$|[^a-z])', re.I)


def _tracking(key):
    return key.lower().startswith('utm_') or key.lower() in {'gclid', 'fbclid', 'msclkid'}


def _official_url(value):
    """Strip fragments/tracking only; retain document-selecting query fields."""
    if not isinstance(value, str) or re.search(r'[\x00-\x20\\]', value):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname or ''
        if (parts.scheme not in {'http', 'https'} or parts.username is not None
                or parts.password is not None or parts.port is not None
                or not re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)*', host)
                or not (host.endswith('.go.kr') or host == 'lh.or.kr' or host.endswith('.lh.or.kr'))):
            return None
        query = '&'.join(part for part in parts.query.split('&')
                         if part and not _tracking(unquote_plus(part.split('=', 1)[0])))
        return urlunsplit((parts.scheme, host, parts.path, query, ''))
    except ValueError:
        return None


def eum_notice_id(url):
    """Return EUM's canonical notice seq, never follow a supplied URL.

    The route and key are the ones emitted by law_sources.public_url('EUM', id).
    This is deliberately not a generic redirect or arbitrary-host resolver.
    """
    clean = _official_url(url)
    if not clean:
        return None
    parts = urlsplit(clean)
    if (parts.hostname not in {'www.eum.go.kr', 'eum.go.kr'}
            or parts.path != '/web/gs/gv/gvGosiDet.jsp'):
        return None
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if len(pairs) != 1 or pairs[0][0] != 'seq' or not re.fullmatch(r'[0-9]{1,20}', pairs[0][1]):
        return None
    return pairs[0][1]


def _block(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r'\s+', '', value).upper().replace('–', '-').replace('－', '-')
    value = re.sub(r'(?:블록|블럭|BLOCK)$', '', value)
    return value if re.fullmatch(r'[A-Z0-9]+(?:-[A-Z0-9]+)*', value) else None


def _number(value):
    # External numeric strings, booleans, infinity and rounded comparisons are
    # not independent evidence of the requested exact numeric value.
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result > 0 else None
    except InvalidOperation:
        return None


def _day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) else value if type(value) is date else None
    except ValueError:
        return None


def check_height_lead(lead, candidates, *, as_of):
    """Return a source corroboration status, never engine/legal applicability.

    ``lead`` uses url, page (1-based PDF page), block, kind and numeric value.
    ``candidates`` uses numeric_plan_candidates' source/reference/issued_on,
    document_sha256, scope, tier, page, plan_block, kind, value and unit fields.
    Missing page/block, future/unknown issuance, multiple documents/tiers,
    conflicting rows and average/altitude/replacement text require review.
    Exact duplicate local candidates are harmless. Other pages of the same
    document are checked for competing values for the same block and kind.
    """
    if not isinstance(lead, Mapping):
        return SOURCE_REVIEW_REQUIRED
    when = _day(as_of)
    url, block = _official_url(lead.get('url')), _block(lead.get('block'))
    page, kind, value = lead.get('page'), lead.get('kind'), _number(lead.get('value'))
    if (not when or not url or not block or type(page) is not int or page < 1
            or kind not in _UNITS or value is None
            or kind == 'max_floors' and value != value.to_integral_value()):
        return SOURCE_REVIEW_REQUIRED
    if not isinstance(candidates, (list, tuple)):
        return SOURCE_REVIEW_REQUIRED
    identities, matched = set(), False
    for candidate in candidates:
        if not isinstance(candidate, Mapping) or candidate.get('kind') != kind:
            continue
        source = candidate.get('source')
        if not isinstance(source, Mapping):
            continue
        reference = _official_url(source.get('reference'))
        if reference != url or _block(candidate.get('plan_block')) != block:
            continue
        # A candidate-level reference may add #page, but must not silently
        # contradict the independently collected bibliography's document URL.
        if candidate.get('reference') and _official_url(candidate['reference']) != reference:
            return SOURCE_REVIEW_REQUIRED
        issued = _day(source.get('issued_on'))
        digest, tier, scope = (candidate.get(k) for k in ('document_sha256', 'tier', 'scope'))
        number = _number(candidate.get('value'))
        if (not issued or issued > when or not isinstance(digest, str)
                or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)
                or not isinstance(tier, str) or not tier.strip()
                or not isinstance(scope, str) or not scope.strip()
                or candidate.get('unit') != _UNITS[kind] or number is None
                or _AMBIGUOUS.search(' '.join(str(candidate.get(k) or '') for k in ('tier', 'scope', 'clause')))):
            return SOURCE_REVIEW_REQUIRED
        if lead.get('issued_on') is not None and _day(lead['issued_on']) != issued:
            return SOURCE_REVIEW_REQUIRED
        if lead.get('notice_number') is not None:
            compact = lambda text: re.sub(r'\s+', '', str(text)).replace('－', '-').replace('–', '-')
            if not source.get('notice_number') or compact(lead['notice_number']) != compact(source['notice_number']):
                return SOURCE_REVIEW_REQUIRED
        identities.add((digest.lower(), tier, scope, issued, number))
        if type(candidate.get('page')) is int and candidate['page'] == page and number == value:
            matched = True
    return LOCAL_SOURCE_MATCH if matched and len(identities) == 1 else SOURCE_REVIEW_REQUIRED


def _direct_pdf_url(url):
    """Only the publisher/path independently exercised by this repository.

    Nationwide official links remain useful leads, but are not arbitrary fetch
    targets. Add publishers only after verifying their download contracts.
    """
    clean = _official_url(url)
    if not clean:
        return None
    parts = urlsplit(clean)
    if (parts.scheme != 'https' or parts.hostname != 'event.seoul.go.kr'
            or parts.query or not re.fullmatch(r'/snews/data/CN_MST/[A-Za-z0-9_.-]+\.pdf', parts.path)):
        return None
    return clean


def _download_direct_pdf(url):
    import httpx

    started = time.monotonic()
    with httpx.Client(timeout=httpx.Timeout(3, connect=3), follow_redirects=False, trust_env=False) as client:
        with client.stream('GET', url) as response:
            if (response.status_code != 200
                    or response.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/pdf'):
                raise ValueError('not a direct official PDF')
            data = bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                if time.monotonic() - started > 10 or len(data) + len(chunk) > 8_000_000:
                    raise ValueError('official PDF exceeds bounded read')
                data.extend(chunk)
            if not data.startswith(b'%PDF-'):
                raise ValueError('not PDF bytes')
            return bytes(data)


def _direct_pdf_pages(raw, selected):
    from pypdf import PdfReader

    if not isinstance(raw, bytes) or len(raw) > 8_000_000 or not raw.startswith(b'%PDF-'):
        raise ValueError('invalid PDF')
    reader = PdfReader(BytesIO(raw), strict=True)
    if reader.is_encrypted or len(reader.pages) > 300 or selected > len(reader.pages):
        raise ValueError('PDF page/encryption limit')
    pages, total = [], 0
    for number in sorted({*range(1, min(3, len(reader.pages)) + 1), selected}):
        text = reader.pages[number-1].extract_text() or ''
        total += len(text)
        if len(text) > 40_000 or total > 140_000:
            raise ValueError('PDF extracted text limit')
        pages.append({'page': number, 'text': text, 'text_sha256': sha256(text.encode()).hexdigest()})
    return pages


def _seoul_notice_identity(text, when):
    # The signing date must follow the same notice's own heading. A gazette's
    # cover date, PDF metadata or a referenced historical amendment is not
    # enough. Multiple notices on the selected page are deliberately ambiguous.
    headers = list(re.finditer(r'(?:^|\n)\s*서울특별시\s*(고시|공고)\s*제\s*'
                              r'(20[0-9]{2})\s*[-－–]\s*([0-9]{1,6})\s*호', text))
    if len(headers) != 1:
        return None
    header = headers[0]
    section = text[header.end():]
    # The next entry in a gazette may have a different issuer. Even a
    # secondary heading with indeterminate scope makes this page ambiguous.
    if re.search(r'(?m)^[^\n]{0,90}(?:고시|공고)\s*제\s*(?:20\d{2}\s*[-－–]\s*)?\d+\s*호', section):
        return None
    signatures = list(re.finditer(r'(20[0-9]{2})\s*년\s*([0-9]{1,2})\s*월\s*'
                                 r'([0-9]{1,2})\s*일\s*서울특별시장', section[:2500]))
    if len(signatures) != 1:
        return None
    signature = signatures[0]
    try:
        issued = date(*(int(v) for v in signature.groups()))
    except ValueError:
        return None
    if issued > when or issued.year != int(header[2]):
        return None
    number = f'{int(header[2])}-{int(header[3])}'
    title = next((line.strip() for line in section.splitlines() if line.strip()), '')
    return number, issued.isoformat(), '서울특별시'+header[1]+' 제'+number+'호', section, title


def collect_linked_pdf_candidates(leads, sheet, as_of, *, fetch=None):
    """Boundedly verify at most two new direct PDFs from a known publisher.

    Returns transient numeric candidates only. Failures, unknown publishers,
    missing notice/signing date, ambiguous rows, and missing page/block produce
    no candidates. No originals or extracted values are persisted. The injected
    ``fetch(url) -> bytes`` is for collector tests; production uses the bounded
    HTTPS reader. Each supplied lead has check_height_lead's ordinary fields.
    """
    from .plan_tracking import exact_lot_match, numeric_plan_candidates, sheet_name_matches, sheet_plan_names, site_identity
    from .vworld import ProviderError

    when = _day(as_of)
    if (not when or not isinstance(leads, (list, tuple)) or not isinstance(sheet, Mapping)
            or sheet.get('identity_status') != 'PNU_AND_VISIBLE_LOT_MATCHED'):
        return []
    try:
        identity = site_identity(sheet)
    except (ValueError, TypeError, KeyError, IndexError, ProviderError):
        return []
    wanted, pages_by_url = {}, {}
    for lead in leads:
        if not isinstance(lead, Mapping):
            continue
        url, page = _direct_pdf_url(lead.get('url')), lead.get('page')
        if (not url or type(page) is not int or not 1 <= page <= 300
                or not _block(lead.get('block')) or lead.get('kind') not in _UNITS
                or _number(lead.get('value')) is None):
            continue
        if url not in wanted and len(wanted) >= 2:
            continue
        # One selected page per document; do not let an external lead cause an
        # unbounded text sweep by repeating many page fragments for one URL.
        if url in pages_by_url and pages_by_url[url] != page:
            continue
        pages_by_url[url] = page
        wanted.setdefault(url, []).append(lead)
    result = []
    for url, document_leads in wanted.items():
        try:
            raw = (fetch or _download_direct_pdf)(url)
            pages = _direct_pdf_pages(raw, pages_by_url[url])
            selected = next(p for p in pages if p['page'] == pages_by_url[url])
            notice = _seoul_notice_identity(selected['text'], when)
            if not notice:
                continue
            number, issued, notice_number, section, title = notice
            names = [name for name in sheet_plan_names(sheet) if sheet_name_matches(name, title)
                     and re.search(r'(?<![가-힣A-Za-z0-9])' + re.escape(name)
                                   + r'(?![가-힣A-Za-z0-9])', title)]
            if not (exact_lot_match(section, identity) or len(names) == 1):
                continue
            source = {'provider': 'SEOUL_GAZETTE', 'record_id': number,
                      'notice_number': notice_number,
                      'issued_on': issued, 'reference': url}
            notice_page = dict(selected, text=section, text_sha256=sha256(section.encode()).hexdigest())
            rows = numeric_plan_candidates([notice_page], source, sha256(raw).hexdigest(),
                                           names[0] if len(names) == 1 else None, identity=identity)
            for lead in document_leads:
                if check_height_lead(lead, rows, as_of=when) == LOCAL_SOURCE_MATCH:
                    result.extend(row for row in rows if row['kind'] == lead['kind']
                                  and _block(row.get('plan_block')) == _block(lead['block'])
                                  and row not in result)
        except Exception:
            # Network, parser, extraction and malformed independent evidence
            # are review failures, never an absence/approval finding.
            continue
    return result
