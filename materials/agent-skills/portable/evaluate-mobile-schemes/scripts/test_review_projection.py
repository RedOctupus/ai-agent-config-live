"""Loss of authority must stop single-task recording without another device command."""
import json
import struct
import zlib
import socketserver
import threading
import time
import tempfile
from pathlib import Path
import unittest
from review_projection import Projector


def screenshot(pixels=b"\0\x12\x34\x56",width=1):
    def part(name,value):
        return struct.pack(">I",len(value))+name+value+struct.pack(">I",zlib.crc32(name+value))
    header=struct.pack(">IIBBBBB",width,1,8,2,0,0,0)
    raw=zlib.compress(pixels)
    return (b"\x89PNG\r\n\x1a\n"+part(b"IHDR",header)+part(b"IDAT",raw[:5])+
            part(b"IDAT",raw[5:])+part(b"IEND",b""))


class StandIn(socketserver.StreamRequestHandler):
    def handle(self):
        command=self.rfile.readline().decode().strip().split(" ")[-1]
        server=self.server
        server.calls.append(command)
        if command=="watch" and server.watch:
            server.attached.set()
        orphan=server.orphan
        missing=server.pending and not (server.repeats and "refresh" in server.calls)
        self.wfile.write(json.dumps(dict(active=command!="stop",initialized=not (server.delayed_size and command=="photo"),ready=not missing,
                      visible=server.visible,lastFrame=0 if missing else 90,
                      pixels=24,elapsed=100,elapsedNow=120,
                      target="cn.lab.test",encoded=0 if missing else 1,watch=server.attached.is_set(),
                      partial=orphan,reason="owner disconnected" if orphan else "completed",
                      decoded=True,frames=2,first=10,last=250,duration=.24,audio=False)).encode()+b"\n")
        if command=="image":
            self.wfile.flush()
            time.sleep(.08)
            self.wfile.write(getattr(server,"picture",screenshot()))
        if orphan and command=="stop":
            server.orphan=False
            self.wfile.write(b"\0\0\0\x14ftypisom"+bytes(128))
        self.wfile.flush()
        if command=="watch" and server.watch:
            self.rfile.read(1)
            server.lost.set()


class Lease(unittest.TestCase):
    def setUp(self):
        server=socketserver.ThreadingTCPServer(("127.0.0.1",0),StandIn)
        server.daemon_threads=True
        self.server=server
        server.calls=[]
        server.visible=True
        server.pending=False
        server.delayed_size=False
        server.repeats=True
        server.orphan=False
        server.watch=True
        server.attached,server.lost=threading.Event(),threading.Event()
        thread=threading.Thread(target=lambda:server.serve_forever(.02),daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.revoke=threading.Event()
        self.addCleanup(self.revoke.set)
        def check():
            if self.revoke.is_set():
                raise InterruptedError("接管")
        self.capture=Projector(dict(mode="single-task",target="cn.lab.test",serial="dev",task=7,
                         port=server.server_address[1],ticket="a"*48),"cn.lab.test","dev",check)

    def test_takeover_closes_the_owner_channel_without_further_device_commands(self):
        self.capture.start()
        self.revoke.set()
        previously=list(self.server.calls)
        self.assertTrue(self.server.lost.wait(.5))
        self.assertEqual(previously,self.server.calls)
        with self.assertRaises((InterruptedError,ValueError)):
            self.capture.image(None)

    def test_no_owner_support_blocks_before_the_recording_begins(self):
        self.server.watch=False
        with self.assertRaises(ValueError):
            self.capture.start()
        self.assertNotIn("start",self.server.calls)

    def test_waiting_static_content_can_produce_a_first_frame_with_no_duplicate_action(self):
        self.server.pending=True
        self.capture.start(photo=True)
        self.capture.stop()
        self.assertEqual(self.server.calls.count("watch"),1)
        self.assertEqual(self.server.calls.count("photo"),1)
        self.assertEqual(self.server.calls.count("refresh"),1)
        self.assertNotIn("start",self.server.calls)

    def test_a_first_frame_cannot_be_used_before_the_reported_window_size_is_ready(self):
        self.server.delayed_size=True
        raw=self.capture.start(photo=True)
        self.capture.stop()
        self.assertTrue(raw["initialized"])
        self.assertEqual(self.server.calls,["watch","photo","beat","stop"])

    def test_an_invisible_target_is_never_refreshed(self):
        self.server.pending=True
        self.server.visible=False
        with self.assertRaises(ValueError):
            self.capture.start(photo=True)
        self.assertNotIn("refresh",self.server.calls)
        self.assertTrue(self.server.lost.wait(1))

    def test_a_stalled_first_frame_stops_without_repeated_refresh(self):
        self.server.pending=True
        self.server.repeats=False
        with self.assertRaises(ValueError):
            self.capture.start(photo=False)
        self.assertEqual(self.server.calls.count("refresh"),1)
        self.assertEqual(self.server.calls.count("start"),1)
        self.assertTrue(self.server.lost.wait(1))

    def test_returned_while_closing_cannot_certify_another_image(self):
        self.capture.start(photo=True)
        disconnect=self.capture.disconnect
        def returned():
            disconnect()
            self.revoke.set()
        self.capture.disconnect=returned
        with self.assertRaises(InterruptedError):
            self.capture.stop()
        self.assertTrue(self.server.lost.wait(.5))
        self.assertEqual(self.server.calls,["watch","photo","stop"])

    def test_an_authorized_normal_finish_detaches_exactly_once(self):
        self.capture.start(photo=True)
        self.capture.stop()
        self.assertTrue(self.server.lost.wait(.5))
        self.assertEqual(self.server.calls,["watch","photo","stop"])

    def test_an_orphan_is_not_overwritten_by_the_next_business_action(self):
        self.server.orphan=True
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"interrupted.mp4"
            self.capture.recover_to=lambda:path
            self.capture.start(photo=True)
            self.capture.stop()
            self.assertEqual(path.read_bytes()[4:8],b"ftyp")
            self.assertTrue(self.server.lost.wait(.5))
            self.assertEqual(self.server.calls,["watch","stop","photo","stop"])

    def test_no_recovery_location_preserves_the_interrupted_original(self):
        self.server.orphan=True
        with self.assertRaises(ValueError):
            self.capture.start(photo=True)
        self.assertTrue(self.server.lost.wait(.5))
        self.assertEqual(self.server.calls,["watch"])
        self.assertTrue(self.server.orphan)

    def test_a_live_capture_with_incomplete_or_corrupted_pixels_never_becomes_an_original(self):
        good=screenshot()
        damaged=good[:42]+bytes([good[42]^1])+good[43:]
        with tempfile.TemporaryDirectory() as directory:
            self.capture.start(photo=True)
            for n,raw in enumerate((good[:24],good[:-3],damaged,screenshot(b"\0"),
                                    screenshot(b"\7aaa"),screenshot(width=4000000000))):
                self.server.picture=raw
                target=Path(directory)/f"{n}.png"
                with self.subTest(n=n):
                    with self.assertRaises(ValueError):
                        self.capture.image(target)
                    self.assertFalse(target.exists())
            self.server.picture=good
            target=Path(directory)/"complete.png"
            self.capture.image(target)
            self.assertEqual(target.read_bytes(),good)
            self.capture.stop()

    def test_timestamp_is_captured_before_the_payload_can_delay_the_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            self.capture.start(photo=True)
            before=time.time()
            shot=self.capture.image(Path(directory)/"screen.png")
            after=time.time()
            self.capture.stop()
            lower,upper=shot["host_window"]
            self.assertLessEqual(before,lower)
            self.assertLessEqual(lower,upper)
            self.assertGreater(after-upper,.04)
