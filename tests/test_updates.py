import unittest
import json
from unittest import TestCase
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError
from tv_converter.updates import *


def release(version='1.4'):
    tag='v'+version
    return {'tag_name':tag,'assets':[{'name':f'tv_converter_{version}_{suffix}',
            'browser_download_url':f'{REPOSITORY_URL}/releases/download/{tag}/tv_converter_{version}_{suffix}'}
            for suffix in ('macos-arm64.zip','macos-x86_64.zip','windows-x86_64.zip','linux-x86_64.tar.gz')]}


class UpdateTests(TestCase):
    def test_numeric_version_order_and_equal_versions(self):
        self.assertGreater(version_number('1.10'),version_number('1.9'))
        self.assertEqual(version_number('v1.3'),version_number('1.3.0'))
        self.assertIsNone(select_update(release('1.3.0'),'1.3'))
        self.assertIsNone(select_update(release('1.2'),'1.3'))

    def test_selects_each_supported_platform(self):
        for system,machine,suffix in [('Darwin','arm64','macos-arm64.zip'),
                ('Darwin','x86_64','macos-x86_64.zip'),('Windows','AMD64','windows-x86_64.zip'),
                ('Linux','x86_64','linux-x86_64.tar.gz')]:
            with self.subTest(system=system,machine=machine):
                update=select_update(release(),'1.3',system,machine)
                self.assertTrue(update.asset_name.endswith(suffix))
                self.assertTrue(update.url.startswith(REPOSITORY_URL+'/releases/download/'))

    def test_unknown_architecture_and_missing_asset_open_release_page(self):
        update=select_update(release(),'1.3','Linux','aarch64')
        self.assertIsNone(update.asset_name)
        self.assertEqual(update.url,REPOSITORY_URL+'/releases/tag/v1.4')
        r=release();r['assets']=[]
        self.assertIsNone(select_update(r,'1.3','Darwin','arm64').asset_name)

    def test_external_or_unencrypted_download_is_not_used(self):
        for url in ('https://evil.example/installer.zip','http://github.com/Urnguk/tv_converter/releases/download/v1.4/test.zip',
                    'https://github.com/Other/repo/releases/download/v1.4/test.zip'):
            r=release();r['assets'][0]['browser_download_url']=url
            update=select_update(r,'1.3','Darwin','arm64')
            self.assertIsNone(update.asset_name)

    def test_github_size_and_sha256_are_retained(self):
        r=release();r['assets'][0].update(size=100,digest='sha256:'+'a'*64)
        update=select_update(r,'1.3','Darwin','arm64')
        self.assertEqual(update.size,100)
        self.assertEqual(update.sha256,'a'*64)

    def test_draft_prerelease_and_invalid_tags_are_ignored(self):
        for r in [dict(release(),draft=True),dict(release(),prerelease=True),
                  release('1.4-beta'),release('../other')]:
            self.assertIsNone(select_update(r,'1.3'))

    @patch('tv_converter.updates.urlopen')
    def test_request_uses_timeout_and_verified_tls(self,open_url):
        response=MagicMock();response.read.return_value=json.dumps(release()).encode()
        open_url.return_value.__enter__.return_value=response
        self.assertEqual(check_for_update('1.3').version,'1.4')
        self.assertEqual(open_url.call_args.kwargs['timeout'],8)
        self.assertEqual(open_url.call_args.kwargs['context'].verify_mode,ssl.CERT_REQUIRED)

    @patch('tv_converter.updates.urlopen')
    def test_no_release_is_not_an_error(self,open_url):
        open_url.side_effect=HTTPError(API_URL,404,'Not found',{},None)
        self.assertIsNone(check_for_update('1.3'))


class ArmAndServerUpdateTests(unittest.TestCase):
    def test_native_arm_and_server_assets_are_distinct(self):
        from tv_converter.updates import select_update
        names=['tv_converter_1.3.6_windows-arm64.zip','tv_converter_server_1.3.6_windows-arm64.zip']
        release={'tag_name':'v1.3.6','assets':[{'name':n,'browser_download_url':'https://github.com/Urnguk/tv_converter/releases/download/v1.3.6/'+n,'size':123,'digest':'sha256:'+'a'*64} for n in names]}
        self.assertEqual(select_update(release,'1.3.5','Windows','ARM64').asset_name,names[0])
        self.assertEqual(select_update(release,'1.3.5','Windows','ARM64',profile='server').asset_name,names[1])


class PublishedMetadataTests(TestCase):
    @patch('tv_converter.updates.urlopen')
    def test_manifest_check_does_not_use_rest_api(self,open_url):
        response=MagicMock();response.read.return_value=json.dumps(release()).encode();open_url.return_value.__enter__.return_value=response
        self.assertEqual(check_for_update('1.3').version,'1.4')
        open_url.assert_called_once();self.assertEqual(open_url.call_args.args[0].full_url,MANIFEST_URL)

    @patch('tv_converter.updates.urlopen')
    def test_older_release_without_manifest_uses_api(self,open_url):
        response=MagicMock();response.read.return_value=json.dumps(release()).encode();context=MagicMock();context.__enter__.return_value=response
        open_url.side_effect=[HTTPError(MANIFEST_URL,404,'Not found',{},None),context]
        self.assertEqual(check_for_update('1.3').version,'1.4')
        self.assertEqual(open_url.call_args.args[0].full_url,API_URL)

    @patch('tv_converter.updates._api_retry_after',0)
    @patch('tv_converter.updates.urlopen')
    def test_api_rate_limit_has_retry_time_and_no_repeated_api_calls(self,open_url):
        from tv_converter.updates import RateLimitError
        open_url.side_effect=[HTTPError(MANIFEST_URL,404,'Not found',{},None),HTTPError(API_URL,403,'Limited',{'X-RateLimit-Remaining':'0','X-RateLimit-Reset':str(int(__import__('time').time()+600))},None),HTTPError(MANIFEST_URL,404,'Not found',{},None)]
        with self.assertRaisesRegex(RateLimitError,'Try again after'):check_for_update('1.3')
        with self.assertRaisesRegex(RateLimitError,'Try again after'):check_for_update('1.3')
        self.assertEqual([call.args[0].full_url for call in open_url.call_args_list],[MANIFEST_URL,API_URL,MANIFEST_URL])
