"""VWorld 2.0 adapter. No response caching or raw provider errors in outputs/logs."""
import math
from dataclasses import dataclass, field

import httpx
from .provider_http import provider_client


class ProviderError(Exception):
    def __init__(self, code, message, status=502):
        self.code, self.message, self.status = code, message, status


@dataclass
class VWorld:
    key: str = field(default="", repr=False)
    domain: str = "http://127.0.0.1:8765"
    transport: httpx.BaseTransport | None = field(default=None, repr=False)

    def require_key(self):
        if not self.key:
            raise ProviderError("MISSING_KEY", "브이월드 인증키 설정이 필요합니다. 설정 후 서버를 다시 실행하세요.", 503)

    def request(self, path, params=None):
        self.require_key()
        try:
            with provider_client(timeout=12, transport=self.transport, follow_redirects=False, trust_env=False) as client:
                response = client.get("https://api.vworld.kr/req/" + path,
                                      params={**(params or {}), "key": self.key, "domain": self.domain},
                                      headers={"Referer": self.domain})
            if response.status_code in (401, 403):
                raise ProviderError("AUTH_ERROR", "인증키 또는 등록 도메인을 확인하세요.", 503)
            if response.status_code == 429:
                raise ProviderError("RATE_LIMIT", "제공기관 호출 한도에 도달했습니다. 잠시 후 다시 시도하세요.", 503)
            if response.status_code != 200:
                raise ProviderError("UPSTREAM_ERROR", "브이월드 서버에 연결하지 못했습니다.")
            return response
        except httpx.TimeoutException:
            raise ProviderError("TIMEOUT", "브이월드 응답 시간이 초과됐습니다. 다시 시도하세요.") from None
        except httpx.HTTPError:
            raise ProviderError("CONNECTION_ERROR", "브이월드 연결에 실패했습니다. 네트워크를 확인하세요.") from None

    def data(self, path, params):
        try:
            raw = self.request(path, {"version": "2.0", "format": "json", "errorFormat": "json", **params}).json()
            if not isinstance(raw, dict) or not isinstance(raw.get("response"), dict):
                raise ValueError()
            body = raw["response"]
            status = body["status"]
            if status == "NOT_FOUND":
                return {"result": None, "record": {"total": 0}, "page": {"total": 0}}
            if status == "ERROR":
                error = body.get("error")
                if not isinstance(error, dict):
                    raise ValueError()
                code = str(error.get("code", "UNKNOWN_ERROR"))
                if code in {"INVALID_KEY", "INCORRECT_KEY", "UNAVAILABLE_KEY"}:
                    raise ProviderError("AUTH_ERROR", "인증키 또는 등록 도메인을 확인하세요.", 503)
                if code == "OVER_REQUEST_LIMIT":
                    raise ProviderError("RATE_LIMIT", "제공기관의 호출 한도에 도달했습니다.", 503)
                raise ProviderError("PROVIDER_ERROR", "브이월드가 요청을 처리하지 못했습니다. 입력과 연결 설정을 확인하세요.")
            if status != "OK":
                raise ValueError()
            if not all(isinstance(body.get(k), dict) for k in ("result", "record", "page")):
                raise ValueError()
            return body
        except (ValueError, KeyError, TypeError):
            raise ProviderError("INVALID_RESPONSE", "브이월드 응답 형식을 확인할 수 없습니다.") from None

    def search(self, query, category, page):
        body = self.data("search", {"service": "search", "request": "search", "query": query,
                         "type": "ADDRESS", "category": category, "crs": "EPSG:4326", "size": 10, "page": page})
        try:
            items = (body.get("result") or {}).get("items", [])
            if not isinstance(items, list):
                raise ValueError()
            candidates = []
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("point"), dict):
                    raise ValueError()
                if isinstance(item["point"].get("x"), bool) or isinstance(item["point"].get("y"), bool):
                    raise ValueError()
                x, y = float(item["point"]["x"]), float(item["point"]["y"])
                if not math.isfinite(x) or not math.isfinite(y) or not (-180 <= x <= 180 and -90 <= y <= 90):
                    raise ValueError()
                address = item.get("address") or {}
                if not isinstance(address, dict):
                    raise ValueError()
                candidates.append({"id": str(item["id"]), "road": str(address.get("road", "")),
                                   "parcel": str(address.get("parcel", "")), "point": [x, y]})
            total, pages = int(body["record"]["total"]), int(body["page"]["total"])
            if total < len(candidates) or (total > 0 and not candidates and page <= pages):
                raise ValueError()
            return {"status": "CANDIDATES" if candidates else "NOT_FOUND", "candidates": candidates,
                    "page": page, "total": total, "pages": pages, "crs": "EPSG:4326", "retention": "TRANSIENT_ONLY"}
        except (ValueError, KeyError, TypeError):
            raise ProviderError("INVALID_RESPONSE", "주소 검색 응답의 좌표·목록을 확인할 수 없습니다.") from None

    def parcels(self, lon, lat, page):
        return self._parcels({"geomFilter": f"POINT({lon} {lat})", "buffer": 70}, page)

    def parcel_by_pnu(self, pnu):
        rows = self._parcels({'attrFilter': 'pnu:=:'+pnu}, 1)['collection']['features']
        matches = [row for row in rows if row['properties']['pnu'] == pnu]
        if len(matches) != 1:
            raise ProviderError('PARCEL_GEOMETRY', '저장된 필지의 경계를 찾지 못했습니다. 지도에서 해당 필지를 다시 조회하세요.', 422)
        return matches[0]

    def parcels_viewport(self, west, south, east, north, page):
        values=(west,south,east,north)
        if (not all(math.isfinite(v) for v in values) or not (-180 <= west < east <= 180)
                or not (-85 <= south < north <= 85)
                or (east-west)*111320*math.cos(math.radians((south+north)/2))*(north-south)*111320 > 1_800_000
                or (east-west)*111320*math.cos(math.radians((south+north)/2)) > 4000
                or (north-south)*111320 > 4000):
            raise ProviderError('VIEWPORT_TOO_LARGE','지적 경계를 보려면 지도를 더 확대하세요.',422)
        return self._parcels({"geomFilter": f"BOX({west},{south},{east},{north})"},page)

    def _parcels(self, spatial, page):
        body = self.data("data", {"service": "data", "request": "GetFeature", "data": "LP_PA_CBND_BUBUN",
                         **spatial, "crs": "EPSG:4326",
                         "size": 100, "page": page, "geometry": "true", "attribute": "true"})
        try:
            collection = (body.get("result") or {}).get("featureCollection", {"type": "FeatureCollection", "features": []})
            if not isinstance(collection, dict) or not isinstance(collection.get("features"), list):
                raise ValueError()
            features = []
            for feature in collection["features"]:
                if not isinstance(feature, dict) or not isinstance(feature.get("properties"), dict) or not isinstance(feature.get("geometry"), dict):
                    raise ValueError()
                props, geometry = feature["properties"], feature["geometry"]
                pnu = props["pnu"]
                if not isinstance(pnu, str) or len(pnu) != 19 or not pnu.isascii() or not pnu.isdigit():
                    raise ValueError()
                if geometry["type"] not in {"Polygon", "MultiPolygon"}:
                    raise ValueError()
                polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
                if not isinstance(polygons, list) or not polygons:
                    raise ValueError()
                for polygon in polygons:
                    if not isinstance(polygon, list) or not polygon:
                        raise ValueError()
                    for ring in polygon:
                        if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                            raise ValueError()
                        for point in ring:
                            if not isinstance(point, list) or len(point) != 2 or not all(isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v) for v in point):
                                raise ValueError()
                            if not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90):
                                raise ValueError()
                features.append({"type": "Feature", "geometry": geometry,
                                 "properties": {"pnu": pnu, "label": str(props.get("addr") or props.get("jibun") or pnu),
                                                "map_label": parcel_map_label(props, pnu)}})
            total, pages = int(body["record"]["total"]), int(body["page"]["total"])
            if total > 0 and not features and page <= pages:
                raise ValueError()
            return {"status": "CANDIDATES" if features else "NOT_FOUND", "page": page, "total": total, "pages": pages,
                    "collection": {"type": "FeatureCollection", "features": features}, "retention": "TRANSIENT_ONLY"}
        except (ValueError, KeyError, TypeError):
            raise ProviderError("INVALID_RESPONSE", "필지 응답의 식별자·도형을 확인할 수 없습니다.") from None

    def tile(self, z, x, y):
        self.require_key()
        # Key is never sent to the browser. Tile bytes are not written to disk.
        from urllib.parse import quote
        response = self.request(f"wmts/1.0.0/{quote(self.key, safe='')}/Base/{z}/{y}/{x}.png")
        if not response.content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ProviderError("TILE_ERROR", "지도 타일을 불러오지 못했습니다. 인증·연결을 확인하세요.")
        return response.content


def parcel_map_label(props, pnu):
    """PNU supplies lot number, never land category. Keep provider category only."""
    import re
    number=('산 ' if pnu[10]=='2' else '')+str(int(pnu[11:15]))
    sub=int(pnu[15:19])
    if sub:number+='-'+str(sub)
    jibun=str(props.get('jibun') or '').strip()
    match=re.fullmatch(r'(?:산\s*)?0*([0-9]+)(?:-0*([0-9]+))?\s*([가-힣]{1,8})?',jibun)
    category=''
    if match and jibun.startswith('산')==(pnu[10]=='2') and int(match[1])==int(pnu[11:15]) and int(match[2] or 0)==sub:
        category=match[3] or ''
    direct=str(props.get('jimok') or '').strip()
    if not category and re.fullmatch(r'[가-힣]{1,8}',direct):category=direct
    return number+(' '+category if category else '')
