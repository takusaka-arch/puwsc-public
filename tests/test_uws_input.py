from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest

from puwsc.core import PlanError, Stopped, execute, validate
from puwsc.inputops import activate_window, drag, match_window
from puwsc.uws import convert

class Migration(unittest.TestCase):
    def test_window_activation_keys_and_drag(self):
        steps=validate(convert('''ACW(GETID("サンプル", "TestForm."), 0, 0, 800, 600)
KBD(VK_TAB, CLICK, 50)
KBD(VK_RETURN, CLICK, 25)
BTN(LEFT, DOWN, 40, 50, 0)
// A comment does not break a drag.
BTN(LEFT, UP, 79, 82, 70)
BTN(RIGHT, CLICK, -120, 90, 0)'''.encode()))
        self.assertEqual([x["op"] for x in steps],["app.window","app.activate","app.keys","app.keys","app.drag","app.click_at"])
        self.assertEqual(steps[0]["class_name"],"TestForm.")
        self.assertEqual(steps[1]["width"],800)
        self.assertEqual((steps[3]["keys"],steps[3]["delay_ms"]),("ENTER",25))
        self.assertEqual((steps[4]["x"],steps[4]["to_x"],steps[4]["hold_ms"],steps[4]["space"]),(40,79,70,"screen"))
        self.assertEqual(steps[5]["x"],-120)

    def test_auth_is_manual_and_never_exports_original_keys(self):
        source='''ACW(GETID("サインイン", "TestForm"))
KBD(VK_X, CLICK)
KBD(VK_Y, CLICK)
KBD(VK_ENTER, CLICK)
SLEEP(1)
ACW(GETID("テスト一覧"))
KBD(VK_TAB, CLICK)'''
        plan=convert(source.encode("cp932"))
        self.assertNotIn("VK_X",repr(plan))
        self.assertNotIn("VK_Y",repr(plan))
        self.assertEqual([s["op"] for s in validate(plan)], ["manual.pause","app.window","app.activate","app.keys"])
        self.assertEqual(plan["steps"][-1]["keys"],"TAB")
        with self.assertRaises(PlanError):
            execute(plan, Event(), lambda _:None, ".")
        history=[]
        class Fake:
            def __init__(self, *_): pass
            def run(self,s,_): history.append(s["op"])
        execute(plan, Event(), lambda _:None, ".", desk_factory=Fake, manual=lambda _: (history.append("manual") or True))
        self.assertEqual(history,["manual","app.window","app.activate","app.keys"])
        with self.assertRaises(Stopped):
            execute(plan,Event(),lambda _:None,".",manual=lambda _:False)

    def test_ambiguous_or_unsupported_forms_stop_preflight(self):
        for action in ["BTN(LEFT, DOWN, 10, 11)", "BTN(LEFT, DOWN, 10, 11)\nBTN(RIGHT, UP, 12, 14)",
                       "KBD(VK_TAB, DOWN)", 'ACW(GETID("Example"), 8, 0, SIZE)', "MOUSEORG(0)\nBTN(LEFT, CLICK, 11, 12)"]:
            with self.subTest(action=action), self.assertRaises(PlanError):
                validate(convert(('ACW(GETID("Example"))\n'+action).encode()))

    def test_getid_exact_then_unique_partial(self):
        fixtures = [(1,"Report helper","Test2"),(2,"Report","Test1"),(3,"Reporting","Other")]
        self.assertEqual(match_window(fixtures,"Report","Test",True),2)
        self.assertEqual(match_window(fixtures,"Report","Test2",True),1)
        self.assertIsNone(match_window(fixtures,"Report","Test2",False))
        with self.assertRaises(RuntimeError):
            match_window(fixtures,"Repo","",True)

    def test_does_not_steal_focus_from_a_child_of_active_window(self):
        changed = []
        window = SimpleNamespace(handle=1, set_focus=lambda:changed.append(True))
        win32 = SimpleNamespace(GetAncestor=lambda hwnd,_:hwnd, GetForegroundWindow=lambda:1)
        self.assertEqual(activate_window(window,win32),1)
        self.assertEqual(changed,[])

    def test_drag_validates_both_points_and_releases_even_on_cancel(self):
        rect=SimpleNamespace(left=20,top=30,width=lambda:100,height=lambda:100)
        win=SimpleNamespace(rectangle=lambda:rect)
        point=[(0,0)]
        top=SimpleNamespace(GetForegroundWindow=lambda:1,GetAncestor=lambda h,_:h,
                            WindowFromPoint=lambda xy:1 if xy[0] < 100 else 2,
                            GetCursorPos=lambda:point[0])
        calls=[];stop=Event()
        def press(button,coords):
            point[0]=coords;calls.append(("down",coords))
        def move(coords):
            point[0]=coords;calls.append(("move",coords))
        def release(button,coords):
            calls.append(("up",coords))
        mouse=SimpleNamespace(press=press,move=move,release=release)
        step={"space":"screen","x":30,"y":40,"to_x":60,"to_y":65}
        drag(mouse,top,win,1,stop,step)
        self.assertEqual(calls,[("down",(30,40)),("move",(60,65)),("up",(60,65))])
        calls.clear()
        with self.assertRaises(RuntimeError):
            drag(mouse,top,win,1,stop,{**step,"to_x":105})
        self.assertEqual(calls,[])
        mouse.press=lambda button,coords:(press(button,coords),stop.set())
        with self.assertRaises(Stopped):
            drag(mouse,top,win,1,stop,step)
        self.assertEqual(calls,[("down",(30,40)),("up",(30,40))])

    def test_btn_omission_expressions_wheel_middle_and_loops(self):
        source = '''ACW(GETID("Demo"))
x = 90
y = 100
FOR i = 1 TO 2
    BTN(MIDDLE, 0, x + i, y, 10)
NEXT
BTN(WHEEL, -2, x, y)
BTN(RIGHT)
BTN(TOUCH, CLICK, x, y)
BTN(MIDDLE, DOWN, x, y)
MMV(x + 10, y, 100)
BTN(MIDDLE, UP, x + 20, y, 50)
'''
        seen = []
        class Desk:
            def __init__(self, *_):
                pass
            def run(self, step, timeout):
                seen.append(step)
        execute(convert(source.encode()), Event(), lambda _: None, ".", desk_factory=Desk)
        pointers = seen[2:]
        self.assertEqual([p["button"] for p in pointers], ["middle", "middle", "wheel", "right", "touch", "middle"])
        self.assertEqual([p["x"] for p in pointers[:2]], [91, 92])
        self.assertEqual(pointers[2]["notches"], -2)
        self.assertNotIn("x", pointers[3])
        self.assertEqual(pointers[-1]["op"], "app.drag")
        self.assertEqual([pointers[-1][k] for k in ("via_x", "to_x", "via_ms", "hold_ms")], [100, 110, 100, 50])

    def test_btn_does_not_guess_arguments(self):
        for script in ('BTN(MIDDLE, CLICK, 42)', 'BTN(WHEEL)', 'BTN(TOUCH, DOWN, 20, 30)',
                       'BTN(LEFT, DOWN, 10, 20)\nMMV(20, 30)\nBTN(RIGHT, UP, 20, 30)'):
            with self.subTest(script=script), self.assertRaises(PlanError):
                validate(convert(('ACW(GETID("Demo"))\n' + script).encode()))

    def test_pointer_blocks_click_or_wheel_over_another_window(self):
        from puwsc.inputops import pointer
        rect = SimpleNamespace(left=0, top=0, width=lambda:100, height=lambda:100)
        window = SimpleNamespace(rectangle=lambda:rect)
        seen = []
        covered = [False]
        gui = SimpleNamespace(WindowFromPoint=lambda _:2 if covered[0] else 1,
                              GetForegroundWindow=lambda:1, GetAncestor=lambda h,_:h,
                              GetCursorPos=lambda:(20, 20))
        def move(**kw):
            seen.append("move")
            covered[0] = True
        mouse = SimpleNamespace(click=lambda **kw:seen.append(kw), move=move,
                                scroll=lambda **kw:seen.append("scroll"))
        pointer(mouse, gui, window, 1, Event(), {"button":"middle"})
        self.assertEqual(seen, [{"button":"middle", "coords":(20, 20)}])
        with self.assertRaises(RuntimeError):
            pointer(mouse, gui, window, 1, Event(), {"button":"wheel", "notches":-2})
        self.assertEqual(seen[-1], "move")
        self.assertNotIn("scroll", seen)
        with self.assertRaises(RuntimeError):
            pointer(mouse, gui, window, 1, Event(), {"button":"left"})

    def test_single_touch_uses_native_frames_and_releases_on_cancel(self):
        import ctypes
        from puwsc.touch import _Touch, tap
        events = []
        def inject(count, pointer):
            p = ctypes.cast(pointer, ctypes.POINTER(_Touch)).contents.pointer
            events.append((count, p.type, p.flags, p.position.x, p.position.y))
            return 1
        tap((15, 25), lambda:None, api=lambda:inject, sleep=lambda _:None)
        self.assertEqual(events, [(1, 2, 0x10006, 15, 25), (1, 2, 0x40000, 15, 25)])
        events.clear()
        stop = Event()
        def verify():
            if stop.is_set():
                raise Stopped()
        with self.assertRaises(Stopped):
            tap((15, 25), verify, api=lambda:inject, sleep=lambda _:stop.set())
        self.assertEqual([item[2] for item in events], [0x10006, 0x48000])
