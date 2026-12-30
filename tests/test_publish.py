from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import errno
from tv_converter.core import publish_output, conversion_workspace, PreservedOutput

class PublishTests(unittest.TestCase):
    def test_publish_does_not_replace_or_truncate(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp);source=d/'ready';source.write_bytes(b'new');target=d/'film.mkv';target.write_bytes(b'original')
            with self.assertRaises(FileExistsError):publish_output(source,target)
            self.assertEqual(target.read_bytes(),b'original');self.assertEqual(source.read_bytes(),b'new')
            target.unlink();publish_output(source,target)
            self.assertEqual(target.read_bytes(),b'new');self.assertFalse(source.exists())
    def test_preserved_output_survives_error_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(PreservedOutput):
                with conversion_workspace(temp) as scratch:
                    (scratch/'ready.mkv').write_bytes(b'verified output')
                    raise PreservedOutput('Cannot publish')
            self.assertEqual((scratch/'ready.mkv').read_bytes(),b'verified output')
            with self.assertRaises(ValueError):
                with conversion_workspace(temp) as abandoned:raise ValueError('failed encode')
            self.assertFalse(abandoned.exists())

    def test_smb_fallback_copies_exclusively(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp);source=d/'ready';source.write_bytes(b'verified'*10000);target=d/'film.mkv'
            with patch('tv_converter.core._rename_noreplace',side_effect=OSError(errno.ENOTSUP,'unsupported')):
                publish_output(source,target)
                self.assertEqual(target.read_bytes(),b'verified'*10000)
                source.write_bytes(b'other')
                with self.assertRaises(FileExistsError):publish_output(source,target)
                self.assertEqual(target.read_bytes(),b'verified'*10000)

    def test_smb_copy_cancellation_keeps_verified_file(self):
        from tv_converter.core import Runner,Cancelled
        import threading
        with tempfile.TemporaryDirectory() as temp:
            source=Path(temp)/'ready';source.write_bytes(b'verified output');target=Path(temp)/'film.mkv'
            event=threading.Event();event.set()
            with patch('tv_converter.core._rename_noreplace',side_effect=OSError(errno.ENOTSUP,'unsupported')):
                with self.assertRaises(Cancelled):publish_output(source,target,Runner(event))
            self.assertEqual(source.read_bytes(),b'verified output')
