import importlib.util,json,os
from pathlib import Path
import tempfile,unittest
s=importlib.util.spec_from_file_location('release_tree',Path(__file__).resolve().parents[1]/'tools/release_tree.py');r=importlib.util.module_from_spec(s);s.loader.exec_module(r)
class ReleaseTests(unittest.TestCase):
 def setup_tree(self,d):
    source=Path(d)/'source';source.mkdir();out=source/'dist';out.mkdir();(out/'internal-preview.html').write_text('OBSOLETE')
    def builder(stage):(stage/'index.html').write_text('PUBLIC')
    r.build(source,out,builder);return source,out
 def test_stale_output_cannot_reappear(self):
    with tempfile.TemporaryDirectory() as d:
      source,out=self.setup_tree(d);dest=Path(d)/'served';r.publish(out,dest)
      self.assertFalse((dest/'internal-preview.html').exists());self.assertEqual((dest/'index.html').read_text(),'PUBLIC')
 def test_unlisted_file_blocks_publication(self):
    with tempfile.TemporaryDirectory() as d:
      _,out=self.setup_tree(d);(out/'internal-preview.html').write_text('UNLISTED');dest=Path(d)/'served';dest.mkdir();(dest/'index.html').write_text('OLD')
      with self.assertRaises(ValueError):r.publish(out,dest)
      self.assertEqual((dest/'index.html').read_text(),'OLD')
 def test_changed_bytes_block_publication(self):
    with tempfile.TemporaryDirectory() as d:
      _,out=self.setup_tree(d);before=(out/'index.html').stat();(out/'index.html').write_text('SECRET');os.utime(str(out/'index.html'),ns=(before.st_atime_ns,before.st_mtime_ns))
      with self.assertRaises(ValueError):r.publish(out,Path(d)/'served')
 def test_missing_file_blocks_publication(self):
    with tempfile.TemporaryDirectory() as d:
      _,out=self.setup_tree(d);(out/'index.html').unlink()
      with self.assertRaises(ValueError):r.publish(out,Path(d)/'served')
 def test_failed_build_preserves_old_output(self):
    with tempfile.TemporaryDirectory() as d:
      source,out=self.setup_tree(d)
      def bad(stage):raise RuntimeError('builder failed')
      with self.assertRaises(RuntimeError):r.build(source,out,bad)
      self.assertEqual((out/'index.html').read_text(),'PUBLIC')
 def test_source_cannot_be_used_as_output(self):
    with tempfile.TemporaryDirectory() as d:
      source=Path(d)
      with self.assertRaises(ValueError):r.build(source,source,lambda p:None)
 def test_manifest_traversal_refused(self):
    with tempfile.TemporaryDirectory() as d:
      _,out=self.setup_tree(d);(out/r.MANIFEST).write_text(json.dumps({'version':1,'files':{'../private':'0'*64}}))
      with self.assertRaises(ValueError):r.publish(out,Path(d)/'served')
 def test_external_build_link_refused(self):
    with tempfile.TemporaryDirectory() as d:
      source=Path(d)/'source';source.mkdir();outside=Path(d)/'private';outside.write_text('PRIVATE')
      def builder(stage):(stage/'index.html').symlink_to(outside)
      with self.assertRaises(ValueError):r.build(source,source/'dist',builder)
 def test_internal_media_links_survive(self):
    with tempfile.TemporaryDirectory() as d:
      source=Path(d)/'source';source.mkdir()
      def builder(stage):
       (stage/'photo.webp').write_bytes(b'image');(stage/'news.webp').symlink_to('photo.webp')
      r.build(source,source/'dist',builder);r.verify(source/'dist')
 def test_destination_link_does_not_write_outside_tree(self):
    with tempfile.TemporaryDirectory() as d:
      _,out=self.setup_tree(d);dest=Path(d)/'served';dest.mkdir();outside=Path(d)/'private';outside.write_text('KEEP');(dest/'index.html').symlink_to(outside)
      with self.assertRaises(ValueError):r.publish(out,dest)
      self.assertEqual(outside.read_text(),'KEEP')
if __name__=='__main__':unittest.main()
