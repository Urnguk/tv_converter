from pathlib import Path
import tempfile
import unittest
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
