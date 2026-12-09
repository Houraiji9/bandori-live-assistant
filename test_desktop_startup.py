"""Startup keeps Tk responsive while catalog construction runs off-thread."""
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from desktop import DesktopStartup
from ui_backend import DesktopBackend
from ui.model import ChartRef, Song, Difficulty


class StartupTest(unittest.TestCase):
    def test_catalog_factory_does_not_block_ui_thread(self):
        root=tk.Tk();root.withdraw();main=threading.get_ident();beats=[];ids=[]
        backend=SimpleNamespace(shutdown=Mock())
        def load(_):
            ids.append(threading.get_ident());time.sleep(.16);return backend
        def build(window,loaded,page):
            self.assertIs(loaded,backend);self.assertEqual(threading.get_ident(),main)
            window.after(1,window.quit);return object()
        startup=DesktopStartup(root,backend_factory=load,app_factory=build)
        def beat():beats.append(time.perf_counter());root.after(10,beat)
        root.after(5,beat);root.after(1000,root.quit)
        try:
            root.mainloop()
            self.assertNotEqual(ids,[main]);self.assertGreater(len(beats),8)
            self.assertIsNotNone(startup.app)
        finally:
            for job in root.tk.splitlist(root.tk.call('after','info')):root.after_cancel(job)
            root.destroy()

    def test_missing_local_chart_level_stays_unknown(self):
        book=SimpleNamespace(_metadata={'999999':{'musicTitle':['private local chart']}},_bands={},
                             difficulties=lambda sid:['expert'])
        backend=SimpleNamespace(book=book,_songs={})
        DesktopBackend._index_catalog(backend)
        song=backend._songs[999999]
        self.assertIsNone(song.diff('expert').level)
        self.assertEqual(ChartRef(song,'expert').diff_label,'EXPERT —')


if __name__=='__main__':unittest.main()
