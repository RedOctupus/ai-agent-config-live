"""Outcome boundaries for an unbroken path and an actual, paired pinch."""
import unittest
from review_targets import Layout
from review_script import gesture
from test_review_targets import item,xml,harmony

class Paths(unittest.TestCase):
    def request(self,host='hdc',other=None,**kw):
        nodes=[item('pad',bounds='[0,0][600,900]',type='Canvas')]
        if other:nodes.append(other)
        live=Layout((xml if host=='adb' else harmony)(*nodes),'app')
        node=live.nodes[live.index['id','pad'][0]]
        return gesture(live,node,dict(dict(bounds=[0,0,600,900],at=[200,410],to=[60,410],ms=620,
                                    context='核当前画布双指同时缩放'),**kw))

    def test_single_path_stays_explicit_on_both_devices(self):
        for host in ('adb','hdc'):
            self.assertEqual(self.request(host,via=[[200,600],[60,600]])[0],'path')
            self.assertEqual(self.request(host,second=[[400,410],[540,410]])[0],'pinch')
            self.assertEqual(self.request(host,drag=True,hold_ms=800)[0],'drag')

    def test_never_degrade_bad_trace_to_swipe(self):
        for option in [dict(via=[]),dict(via=[[0,611]]),dict(via=[[2,3]]*12),dict(via=[[200,410]]),
                dict(second=[[400,410],[600,410]]),dict(second=[[400,410],[540,410]],drag=True),
                dict(via=[[123,442]],second=[[400,410],[540,410]]),dict(second=[[400,410],[40,410]]),
                dict(second=[[400,410],[400,410]]),dict(via=[[200,300]],to=None)]:
            with self.subTest(option=option),self.assertRaises(ValueError):self.request('adb',**option)

    def test_obstacle_on_second_finger_or_turn_blocks_the_whole_request(self):
        blocker=item('overlay',bounds='[455,390][500,440]')
        for values in [dict(second=[[400,410],[540,410]]),dict(via=[[550,410]])]:
            with self.assertRaises(ValueError):self.request('adb',blocker,**values)

class Dispatch(unittest.TestCase):
    def test_device_echo_without_corresponding_visuals_cannot_support_a_claim(self):
        from review_provenance import check_drag
        op=dict(gesture=dict(action="drag",at=[251,994],to=[1005,994],backend="uinput",
                             hold_ms=800,travel_ms=720,host_hold_ms=900),
                target="id:pad@251,994→1005,994/720/hold=800",issued=10)
        with self.assertRaisesRegex(ValueError,"同次前后图及录像"):
            check_drag(None,"op",op,[])

    def test_other_phone_route_cannot_be_reused(self):
        from unittest.mock import Mock
        import review_gestures as g
        dev=Mock(prefix=('hdc','-t','127.0.0.1:13682'),capture_port=33421)
        dev.run.return_value=b'127.0.0.1:13682 tcp:33420 localabstract:uitest_socket [Forward]\n'
        with self.assertRaises(ValueError):g.harmony_path(dev,[(200,300),(500,400),(100,500)],660,Mock())
        self.assertEqual(dev.run.call_count,1)

    def test_short_or_unknown_android_helper_is_never_invoked(self):
        from unittest.mock import Mock
        import review_gestures as g
        dev=Mock(adb=True,pinch_sha=None)
        dev.shell.side_effect=[b'35',b'1']
        with self.assertRaises(ValueError):g.ready(dev,'pinch')
        self.assertEqual(dev.shell.call_count,2)
        dev.pinch_sha='a'*64
        dev.shell.side_effect=[b'35',b'1',b'package:/data/app/cn.mobilelab.touch/base.apk',b'b'*64]
        with self.assertRaises(ValueError):g.ready(dev,'pinch')

    def test_takeover_between_corners_does_not_replay_down(self):
        from unittest.mock import Mock
        import review_gestures as g
        dev=Mock()
        dev.focus.side_effect=[None,None,InterruptedError('stop')]
        with self.assertRaises(InterruptedError):
            g.android_path(dev,[(30,30),(70,40),(20,30)],100)
        self.assertEqual([c.args[3] for c in dev.shell.call_args_list],['DOWN','MOVE'])

    def test_device_hold_echo_is_not_a_host_observation(self):
        from review_device import motion_receipt
        r=motion_receipt('drag',(12,20),(210,200),(700,800),dict(backend='uinput',hold_ms=800,travel_ms=700))
        self.assertEqual(r['backend'],'uinput')
        self.assertNotIn('host_hold_ms',r)

    def test_receipt_keeps_the_second_touch_and_only_transport_facts(self):
        from review_device import motion_receipt
        r=motion_receipt('pinch',(20,20),(10,20),(720,((40,20),(50,20))),dict(fingers=2,verdict='accepted'))
        self.assertEqual(r['second'],[[40,20],[50,20]])
        self.assertNotIn('verdict',r)

class Echo(unittest.TestCase):
    def test_incomplete_or_different_harmony_gesture_is_not_success(self):
        from unittest.mock import Mock
        from review_gestures import transmit
        dev=Mock(adb=False)
        for msg in (b'wrong number of parameters', b'pressTimems:8000\ntotalTimeMs:1520\n'):
            dev.shell.return_value=msg
            with self.assertRaises(ValueError):transmit(dev,'drag',(10,20),(240,20),(720,800),Mock())
        dev.shell.return_value=b'fingerCount:1\nsmoothTimeMs:680\n'
        with self.assertRaises(ValueError):transmit(dev,'pinch',(20,20),(10,20),(680,((60,20),(70,20))),Mock())
