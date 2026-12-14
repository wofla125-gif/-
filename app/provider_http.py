"""Do not mistake a broken local TLS installation for provider authentication."""
import httpx


def provider_client(**kwargs):
    try:
        return httpx.Client(**kwargs)
    except OSError:
        from .vworld import ProviderError
        raise ProviderError('TLS_RUNTIME_ERROR',
            '앱의 HTTPS 인증서 구성 파일을 읽지 못했습니다. 설치 런타임 복구가 필요합니다. API 키·등록 URL 오류가 아닙니다.', 503) from None
