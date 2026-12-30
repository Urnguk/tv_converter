"""Check public GitHub releases; installation stays under the user's control."""
from dataclasses import dataclass
import json
import platform
import re
import ssl
import time
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
import certifi

REPOSITORY_URL = 'https://github.com/Urnguk/tv_converter'
LATEST_RELEASE_URL = REPOSITORY_URL + '/releases/latest'
API_URL = 'https://api.github.com/repos/Urnguk/tv_converter/releases/latest'
MANIFEST_URL = REPOSITORY_URL + '/releases/latest/download/update.json'
_api_retry_after=0


class RateLimitError(OSError):pass


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    asset_name: str | None = None
    size: int | None = None
    sha256: str | None = None


def version_number(value):
    value = value.removeprefix('v')
    if not re.fullmatch(r'\d+(?:\.\d+){0,2}', value):
        raise ValueError('Not a stable numeric version')
    parts = tuple(map(int, value.split('.')))
    return parts + (0,) * (3 - len(parts))


def select_update(release, current_version, system=None, machine=None, profile="desktop"):
    if release.get('draft') or release.get('prerelease'):
        return None
    tag = release.get('tag_name', '')
    try:
        if version_number(tag) <= version_number(current_version):
            return None
    except ValueError:
        return None
    version = tag.removeprefix('v')
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    suffix = None
    if system == 'Darwin':
        suffix = {'arm64':'macos-arm64.zip', 'aarch64':'macos-arm64.zip',
                  'x86_64':'macos-x86_64.zip', 'amd64':'macos-x86_64.zip'}.get(machine)
    elif system == 'Windows':
        suffix = {'amd64':'windows-x86_64.zip','x86_64':'windows-x86_64.zip',
                  'arm64':'windows-arm64.zip','aarch64':'windows-arm64.zip'}.get(machine)
    elif system == 'Linux' and machine in ('amd64','x86_64'):
        suffix = 'linux-x86_64.tar.gz'
    prefix = 'tv_converter_server_' if profile == 'server' else 'tv_converter_'
    expected = f'{prefix}{version}_{suffix}' if suffix else None
    for asset in release.get('assets', []):
        if expected and asset.get('name') == expected:
            url = asset.get('browser_download_url', '')
            parsed = urlparse(url)
            if (parsed.scheme == 'https' and parsed.netloc == 'github.com' and
                parsed.path.startswith(f'/Urnguk/tv_converter/releases/download/{quote(tag, safe="")}/')):
                digest = asset.get('digest') or ''
                sha256 = digest[7:] if re.fullmatch(r'sha256:[0-9a-f]{64}', digest) else None
                size = asset.get('size')
                return Update(version, url, expected, size if isinstance(size,int) else None, sha256)
    return Update(version, REPOSITORY_URL + '/releases/tag/' + quote(tag, safe=''))


def check_for_update(current_version, profile="desktop"):
    global _api_retry_after
    context = ssl.create_default_context(cafile=certifi.where())
    def read(url):
        request=Request(url,headers={'Accept':'application/vnd.github+json','User-Agent':f'TV-Converter/{current_version}'})
        with urlopen(request,timeout=8,context=context) as response:
            raw = response.read(2_000_001)
        if len(raw)>2_000_000:raise ValueError('GitHub release response was too large.')
        value=json.loads(raw)
        if not isinstance(value,dict):raise ValueError('GitHub returned an unexpected release response.')
        return value
    # Published release metadata avoids requiring every installation to spend
    # the small unauthenticated REST quota shared by a public/VPN IP.
    try:release=read(MANIFEST_URL)
    except HTTPError as exc:
        if exc.code!=404:raise
        exc.close();release=None
    except (URLError,TimeoutError):release=None
    if release is None:
        if time.time()<_api_retry_after:
            when=datetime.fromtimestamp(_api_retry_after).astimezone().strftime('%H:%M %Z')
            raise RateLimitError(f'GitHub temporarily limited update checks. Try again after {when}, or download from Releases.')
        try:release=read(API_URL)
        except HTTPError as exc:
            if exc.code==404:exc.close();return None
            if exc.code in (403,429) and (exc.headers.get('X-RateLimit-Remaining')=='0' or exc.code==429 or exc.headers.get('Retry-After')):
                try:_api_retry_after=max(time.time()+60,float(exc.headers.get('X-RateLimit-Reset',0)),time.time()+float(exc.headers.get('Retry-After',0)))
                except (TypeError,ValueError):_api_retry_after=time.time()+60
                exc.close()
                when=datetime.fromtimestamp(_api_retry_after).astimezone().strftime('%H:%M %Z')
                raise RateLimitError(f'GitHub temporarily limited update checks. Try again after {when}, or download from Releases.') from exc
            raise
    return select_update(release, current_version, profile=profile)
