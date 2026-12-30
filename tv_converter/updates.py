"""Check public GitHub releases; installation stays under the user's control."""
from dataclasses import dataclass
import json
import platform
import re
import ssl
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
import certifi

REPOSITORY_URL = 'https://github.com/Urnguk/tv_converter'
LATEST_RELEASE_URL = REPOSITORY_URL + '/releases/latest'
API_URL = 'https://api.github.com/repos/Urnguk/tv_converter/releases/latest'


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
    request = Request(API_URL, headers={'Accept':'application/vnd.github+json',
                                      'User-Agent':f'TV-Converter/{current_version}'})
    context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urlopen(request, timeout=8, context=context) as response:
            raw = response.read(2_000_001)
    except HTTPError as exc:
        if exc.code == 404:
            return None  # The repository may not have a published release yet.
        raise
    if len(raw) > 2_000_000:
        raise ValueError('GitHub release response was too large.')
    release = json.loads(raw)
    if not isinstance(release, dict):
        raise ValueError('GitHub returned an unexpected release response.')
    return select_update(release, current_version, profile=profile)
