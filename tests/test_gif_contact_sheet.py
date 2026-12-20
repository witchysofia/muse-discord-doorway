from pathlib import Path
import sys, tempfile, unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from gif_contact_sheet import contact_sheet
class GifTests(unittest.TestCase):
    def test_samples_frames(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"x.gif"; out=Path(d)/"sheet.png"
            frames=[Image.new("RGB",(20,10),c) for c in [(255,0,0),(0,255,0),(0,0,255)]]
            frames[0].save(src,save_all=True,append_images=frames[1:],duration=100,loop=0)
            meta=contact_sheet(src,out,frames=3)
            self.assertTrue(out.exists()); self.assertEqual(meta["frames_total"],3); self.assertEqual(meta["frames_sampled"],[0,1,2])
if __name__=="__main__": unittest.main()
