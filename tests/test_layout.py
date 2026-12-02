"""Desktop regression checks for layout/state; Android rendering needs a device."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class AnimatorDouble:
    pending = []

    def __init__(self, view):
        self.view, self.end, self.values = view, None, {}

    def __getattr__(self, name):
        if name in {"alpha", "scaleX", "scaleY", "translationX"}:
            def target(value):
                self.values[name] = value
                return self
            return target
        if name in {"setDuration", "setInterpolator"}:
            return lambda value: self
        raise AttributeError(name)

    def withEndAction(self, callback):
        self.end = callback
        return self

    def cancel(self):
        self.view.animation_token += 1
        self.end, self.values = None, {}

    def start(self):
        values, end = self.values, self.end
        self.values, self.end = {}, None
        token = self.view.animation_token = getattr(self.view, "animation_token", 0) + 1

        def finish():
            if self.view.animation_token != token:
                return
            for name, value in values.items():
                setattr(self.view, name, value)
            if end:
                end()
        self.pending.append(finish)

    @classmethod
    def flush(cls):
        while cls.pending:
            cls.pending.pop(0)()


class ViewDouble:
    VISIBLE = 0
    INVISIBLE = 4
    GONE = 8
    IMPORTANT_FOR_ACCESSIBILITY_NO = 2
    IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS = 4
    IMPORTANT_FOR_AUTOFILL_NO = 2
    IMPORTANT_FOR_CONTENT_CAPTURE_NO = 2
    MeasureSpec = SimpleNamespace(EXACTLY=1, makeMeasureSpec=lambda size, mode: size)

    def __init__(self, parent=None, x=0, width=48, y=0, height=48):
        self.parent, self.x, self.width = parent, x, width
        self.y, self.height = y, height
        self.alpha, self.accessibility, self.visibility = 1.0, 0, 0
        self.focusable, self.touch_focusable, self.text = True, True, ""
        self.scaleX, self.scaleY, self.animation_token = 1.0, 1.0, 0
        self.translation_x, self.haptics = 0.0, 0
        self.measure_count = 0
        self.animator = AnimatorDouble(self)
        self.padding = (0, 9, 0, 10)
        self.params = SimpleNamespace(rightMargin=0)

    def animate(self):
        return self.animator

    def __getattr__(self, name):
        getters = {
            "getParent": self.parent, "getX": self.x, "getY": self.y, "getTop": self.y,
            "getLeft": self.x, "getTranslationX": self.translation_x,
            "getWidth": self.width, "getHeight": self.height, "getAlpha": self.alpha,
            "getImportantForAccessibility": self.accessibility,
            "getVisibility": self.visibility, "isFocusable": self.focusable,
            "isFocusableInTouchMode": self.touch_focusable, "getText": self.text,
            "isShown": self.visibility == self.VISIBLE, "isEnabled": True, "getTranslationY": 0,
            "isAttachedToWindow": True, "getWindowVisibility": self.VISIBLE, "isLayoutRequested": False,
            "getPaddingLeft": self.padding[0], "getPaddingTop": self.padding[1],
            "getPaddingRight": self.padding[2], "getPaddingBottom": self.padding[3],
        }
        if name in getters:
            return lambda: getters[name]
        setters = {
            "setAlpha": "alpha", "setImportantForAccessibility": "accessibility",
            "setVisibility": "visibility", "setFocusable": "focusable",
            "setFocusableInTouchMode": "touch_focusable", "setText": "text",
            "setTextColor": "color", "setBackground": "background",
            "setScaleX": "scaleX", "setScaleY": "scaleY",
            "setTranslationX": "translation_x",
        }
        if name in setters:
            return lambda value: setattr(self, setters[name], value)
        if name in {"requestLayout", "clearFocus", "requestFocus",
                    "setContentDescription", "setTranslationY", "setOnClickListener",
                    "setOnLongClickListener", "setGravity", "setTextSize",
                    "setTypeface", "setSingleLine", "setIncludeFontPadding"}:
            return lambda *args: None
        raise AttributeError(name)

    def performHapticFeedback(self, *args):
        self.haptics += 1

    def measure(self, width, height):
        self.measure_count += 1

    def layout(self, left, top, right, bottom):
        self.bounds = (left, top, right, bottom)
        self.x, self.y, self.width, self.height = left, top, right - left, bottom - top

    def removeView(self, view):
        view.parent = None

    def addView(self, view, params):
        view.parent = self

    def getContext(self):
        return None

    def setPadding(self, left, top, right, bottom):
        self.padding = (left, top, right, bottom)

    def getLayoutParams(self):
        return self.params

    def setLayoutParams(self, params):
        self.params = params
        if self.parent is not None:
            self.width = max(1, self.parent.width - self.x - params.rightMargin)

    def getPaint(self):
        return SimpleNamespace(measureText=lambda text: 90)

    def getLocationInWindow(self, position):
        # Android includes a view's pivot-scale transform in window coordinates.
        position[0] = self.x + (1 - self.scaleX) * self.width / 2
        position[1] = self.y + (1 - self.scaleY) * self.height / 2
        parent = self.parent
        while parent is not None:
            position[0] += parent.x
            position[1] += parent.y
            parent = parent.parent

    def getViewTreeObserver(self):
        return SimpleNamespace(isAlive=lambda: True, removeOnPreDrawListener=lambda listener: None,
                               addOnPreDrawListener=lambda listener: None)


class OutlineDouble:
    def setColor(self, value):
        pass

    def setCornerRadius(self, value):
        pass

    def setStroke(self, width, color):
        pass


class LayoutTest(unittest.TestCase):
    # Strict doubles: mirror the real SDK dataclass fields so that an unknown
    # kwarg in create_settings() raises TypeError exactly like on the phone.
    REQUIRED_SWITCH = {"key", "text", "default", "subtext", "icon", "on_change"}
    REQUIRED_SELECTOR = {"key", "text", "default", "items", "icon", "on_change"}
    REQUIRED_INPUT = {"key", "text", "default", "subtext", "icon", "on_change"}
    REQUIRED_TEXT = {"text", "subtext", "icon", "accent", "red", "on_click"}

    def _strict_double(self, kwargs, allowed):
        unknown = set(kwargs) - allowed
        if unknown:
            raise TypeError(f"unknown setting fields: {sorted(unknown)}")
        return SimpleNamespace(**kwargs)

    def test_native_surface_switch_and_cleanup(self):
        self.check_switching(False)

    def test_animated_switch_and_cleanup_during_transition(self):
        self.check_switching(True)

    def setUp(self):
        AnimatorDouble.pending = []
        path = Path(__file__).resolve().parents[1] / "src" / "rc_button.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        compile(tree, str(path), "exec")
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "RcButtonPlugin")
        listener = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "InlinePositionListener")
        namespace = {
            "BasePlugin": object, "View": ViewDouble,
            "PRESET_COMMANDS": ("/rc", "/rct", "/fm", "/lh", "/lc", "/tw", "/propose"),
            "CUSTOM_LABEL": "Своя команда…",
            "System": SimpleNamespace(identityHashCode=id),
            "Looper": SimpleNamespace(myLooper=lambda: "main", getMainLooper=lambda: "main"),
            "Build": SimpleNamespace(VERSION=SimpleNamespace(SDK_INT=35)),
            "AndroidR": SimpleNamespace(id=SimpleNamespace(edit=1)),
            "WindowManager": SimpleNamespace(LayoutParams=SimpleNamespace(
                SOFT_INPUT_STATE_ALWAYS_VISIBLE=5, SOFT_INPUT_ADJUST_RESIZE=16)),
            "__version__": next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "__version__"),
            "AndroidUtilities": SimpleNamespace(dp=int, showKeyboard=lambda view: None),
            "get_private_field": lambda obj, key: getattr(obj, key, None),
            "get_last_fragment": lambda: None,
            "BulletinHelper": SimpleNamespace(
                show_info=lambda message: None, show_success=lambda message: None,
                show_error=lambda message: None),
            "R": lambda callback: callback,
            "CubicBezierInterpolator": SimpleNamespace(EASE_OUT_QUINT=None, DEFAULT=None),
            "HapticFeedbackConstants": SimpleNamespace(KEYBOARD_TAP=1, FLAG_IGNORE_GLOBAL_SETTING=2),
            "jarray": lambda kind: lambda size: [0] * size, "jint": int,
            "GradientDrawable": OutlineDouble,
            "RippleDrawable": lambda *args: args,
            "ColorStateList": SimpleNamespace(valueOf=lambda value: value),
            "TextView": lambda context: ViewDouble(),
            "Gravity": SimpleNamespace(CENTER=1, BOTTOM=2),
            "Typeface": SimpleNamespace(NORMAL=0, create=lambda *args: None),
            "OnClickListener": lambda callback: callback,
            "OnLongClickListener": lambda callback: callback,
            "InlinePositionListener": lambda plugin, state: None,
            "dynamic_proxy": lambda *interfaces: object,
            "ViewTreeObserver": SimpleNamespace(OnPreDrawListener=object),
            "AlertDialogBuilder": lambda activity: SimpleNamespace(
                set_title=lambda title: None, set_items=lambda items, listener: None,
                set_negative_button=lambda text, listener: None, show=lambda: None,
                dismiss=lambda: None),
            # Strict SDK dataclass doubles: an unknown kwarg must raise TypeError,
            # exactly like the real dataclasses, so settings bugs surface in tests.
            "Header": lambda text: SimpleNamespace(text=text, type="header"),
            "Switch": lambda **kw: self._strict_double(kw, self.REQUIRED_SWITCH),
            "Selector": lambda **kw: self._strict_double(kw, self.REQUIRED_SELECTOR),
            "Input": lambda **kw: self._strict_double(kw, self.REQUIRED_INPUT),
            "Text": lambda **kw: self._strict_double(kw, self.REQUIRED_TEXT),
            "AUTO_INTERVALS": (("Выключено", 0), ("Секунды", 30)),
            "CUSTOM_INTERVAL_INDEX": 2,
            "CUSTOM_INTERVAL_LABEL": "Своё время…",
            "MIN_CUSTOM_SECONDS": 0.05,
            "CUSTOM_UNITS": (("Секунды", 1), ("Минуты", 60), ("Часы", 3600)),
            "CUSTOM_MAX_SECONDS": 2592000,
            "run_on_ui_thread": None,  # replaced per-plugin in settings test
            "Theme": SimpleNamespace(getColor=lambda key: key,
                                     key_dialogTextBlack=6, key_dialogTextGray2=7, key_dialogButton=8,
                                     key_windowBackgroundWhiteInputField=9, key_windowBackgroundWhiteInputFieldActivated=10,
                                     key_text_RedRegular=11,
                                     key_glass_defaultText=1, key_glass_defaultIcon=2,
                                     key_chat_messagePanelSend=4, key_chat_messagePanelVoicePressed=5,
                                     key_listSelector=3, createInsetRoundRectDrawable=lambda *args: args,
                                     createSimpleSelectorRoundRectDrawable=lambda *args: args,
                                     createRoundRectDrawable=lambda *args: args),
        }
        class LayoutParams:
            MATCH_PARENT = -1

            def __init__(self, *args):
                pass

        namespace["FrameLayout"] = SimpleNamespace(LayoutParams=LayoutParams)
        exec(compile(ast.Module(body=[listener, node], type_ignores=[]), str(path), "exec"), namespace)
        self.namespace = namespace
        self.plugin_class = namespace["RcButtonPlugin"]
        self.keyboard_requests = []
        namespace["AndroidUtilities"].showKeyboard = self.keyboard_requests.append

    def make_plugin(self, animated=False, storage=None):
        plugin = self.plugin_class()
        plugin.active, plugin.states = True, {}
        plugin.command = lambda: "/rc"
        plugin.chat_key = lambda owner: "0:123"
        plugin.enabled_here = lambda key: True
        storage = {} if storage is None else storage
        plugin.get_setting = lambda key, default=None: animated if key == "animations" else storage.get(key, default)
        plugin.set_setting = lambda key, value, reload_settings=False: storage.__setitem__(key, value)
        plugin.logger = SimpleNamespace(exception=lambda message: self.fail(message))
        # Deterministic auto-mode scheduler: callbacks land in a pending list.
        scheduled = []
        timer_id = [0]

        class TimerDouble:
            def __init__(self, callback):
                self.callback, self.active = callback, True

            def cancel(self):
                self.active = False

        def schedule(func, delay=0):
            token = TimerDouble(func)
            token.delay = delay
            timer_id[0] += 1
            token.id = timer_id[0]
            scheduled.append(token)
            return token

        plugin._auto_scheduled = scheduled
        plugin._run_on_ui = schedule
        self.namespace["run_on_ui_thread"] = schedule
        return plugin

    def make_owner(self):
        owner = ViewDouble(width=346)
        panel = ViewDouble(owner, width=346)
        container = ViewDouble(panel, width=298)
        edit = ViewDouble(container, x=130, width=120)
        slot = ViewDouble(container, x=250)
        owner.attachButton = slot
        owner.getThemedColor = lambda key: {1: -1, 2: -5592406, 3: 0x12000000, 4: -14513710, 5: -1}[key]
        owner.getEditField = lambda: edit
        owner.isEditingMessage = owner.isRecordingAudioVideo = owner.isInScheduleMode = lambda: False
        owner.closeKeyboard = lambda: None
        owner.setCommand = lambda *args: None
        owner.getSlowModeTimer = lambda: None
        fragment = SimpleNamespace(isPaused=lambda: False, getParentActivity=lambda: object(),
                                   getClass=lambda: SimpleNamespace(getName=lambda: "org.telegram.ui.ChatActivity"),
                                   getChatActivityEnterView=lambda: owner)
        self.namespace["get_last_fragment"] = owner.getParentFragment = lambda: fragment
        owner.textFieldContainer = panel
        return owner, panel, edit, slot

    def check_switching(self, animated):
        plugin = self.make_plugin(animated)
        owner, panel, edit, slot = self.make_owner()
        sent = []
        owner.setCommand = lambda *args: sent.append(args)
        button, toggle = ViewDouble(owner), ViewDouble(owner)
        state = dict(owner=owner, panel=panel, edit=edit, button=button, toggle=toggle,
                     key="0:123", manual_input=False, hidden=False)
        plugin.states[id(owner)] = state
        plugin.update_view(owner)
        self.assertEqual(button.bounds, (8, 8, 298, 40))
        self.assertEqual(toggle.bounds, (306, 8, 338, 40))
        self.assertEqual((button.color, toggle.color), (-1, -14513710))
        self.assertEqual(button.background[1], -14513710)
        plugin.send_command(state)
        AnimatorDouble.flush()
        self.assertEqual(len(sent), 1)
        for _ in range(4):
            plugin.show_input(state)
            if animated:
                self.assertTrue(state["manual_input"])
                plugin.send_command(state)
                self.assertEqual(len(sent), 1)
            AnimatorDouble.flush()
            for _ in range(8):
                plugin.update_view(owner)
            self.assertEqual(toggle.bounds, (214, 8, 246, 40))
            self.assertLessEqual(toggle.bounds[2], slot.x)
            self.assertLessEqual(edit.x + edit.width, toggle.bounds[0])
            self.assertEqual(edit.params.rightMargin, 88)
            self.assertEqual((slot.alpha, panel.alpha), (1, 1))
            self.assertEqual(toggle.color, -1)
            self.assertEqual(toggle.background[1], -14513710)
            # Telegram may replace native right margins when controls change.
            edit.params.rightMargin = 52
            plugin.update_view(owner)
            self.assertEqual(edit.params.rightMargin, 88)
            self.assertEqual(toggle.bounds, (214, 8, 246, 40))
            plugin.update_view(owner)
            self.assertEqual(edit.params.rightMargin, 88)
            # Expanded/collapsed bot menu and stale edit bounds must never move
            # the switch away from the attachment slot or over its hit region.
            edit.x, edit.width = 60, 220
            plugin.update_view(owner)
            self.assertEqual(toggle.bounds, (214, 8, 246, 40))
            self.assertEqual(edit.params.rightMargin, 88)
            edit.setLayoutParams(edit.params)
            self.assertLessEqual(edit.x + edit.width, toggle.bounds[0])
            edit.x, edit.width = 130, 120
            plugin.update_view(owner)
            self.assertEqual(toggle.bounds, (214, 8, 246, 40))
            self.assertEqual(edit.params.rightMargin, 88)
            edit.height, edit.y = 96, -48
            slot.y = 10
            plugin.update_view(owner)
            self.assertEqual(toggle.bounds, (214, 18, 246, 50))
            edit.height, edit.y, slot.y = 48, 0, 0
            plugin.update_view(owner)
            plugin.send_command(state)
            self.assertEqual(len(sent), 1)
            plugin.toggle_input(state)
            AnimatorDouble.flush()
            self.assertEqual((slot.alpha, panel.alpha), (1, 0))
            self.assertEqual(panel.visibility, ViewDouble.INVISIBLE)
            self.assertEqual(edit.params.rightMargin, 52)
            edit.params.rightMargin = 0
        plugin.show_input(state)
        AnimatorDouble.flush()
        menu = SimpleNamespace(expanded=True, width=84, isShown=lambda: True)

        def expand(value, animated):
            menu.expanded, menu.width = value, 84 if value else 40
            edit.x = 130 if value else 86
            edit.setLayoutParams(edit.params)

        menu.getWidth = lambda: menu.width
        menu.setExpanded = expand
        owner.botCommandsMenuButton = menu
        plugin.update_view(owner)
        self.assertFalse(menu.expanded)
        for _ in range(8):
            plugin.update_view(owner)
        self.assertFalse(menu.expanded, "Menu must not oscillate after collapse")
        self.assertLessEqual(edit.x + edit.width, toggle.bounds[0])
        # A genuinely wider viewport restores the expanded native menu.
        edit.x = 20
        edit.setLayoutParams(edit.params)
        plugin.update_view(owner)
        self.assertTrue(menu.expanded)
        plugin.update_view(owner)
        self.assertFalse(menu.expanded)
        plugin.toggle_input(state)
        AnimatorDouble.flush()
        self.assertTrue(menu.expanded, "Leaving input restores the menu")
        plugin.show_input(state)
        # Cleanup cancels decorative animation without changing the committed mode.
        plugin.restore(state, remove=True)
        AnimatorDouble.flush()
        if animated:
            self.assertTrue(state["manual_input"])
        self.assertEqual((slot.alpha, panel.alpha), (1, 1))
        self.assertEqual(edit.params.rightMargin, 0)
        self.assertTrue(edit.focusable and edit.touch_focusable)
        self.assertIsNone(button.parent)
        self.assertIsNone(toggle.parent)

    def test_persistent_modes_survive_recreation_and_stay_chat_account_scoped(self):
        storage = {}
        plugin = self.make_plugin(storage=storage)
        owner, _, edit, _ = self.make_owner()
        state = plugin.make_state(owner, edit, "0:123")
        self.assertFalse(state["manual_input"])
        plugin.update_view(owner)
        plugin.show_input(state)
        self.assertEqual(storage["chat_modes"], {"0:123": "input"})
        plugin.remove_view(owner)

        # A fresh plugin instance reads persistent SDK settings on first layout.
        plugin = self.make_plugin(storage=storage)
        owner, panel, edit, _ = self.make_owner()
        state = plugin.make_state(owner, edit, "0:123")
        self.keyboard_requests.clear()
        plugin.update_view(owner)
        self.assertTrue(state["manual_input"])
        self.assertEqual(panel.alpha, 1)
        self.assertEqual(self.keyboard_requests, [], "Restoring input must not open the keyboard")
        self.assertFalse(plugin.preferred_input("1:123"))
        self.assertFalse(plugin.preferred_input("0:456"))
        plugin.toggle_input(state)
        self.assertEqual(storage["chat_modes"]["0:123"], "command")
        plugin.remove_view(owner)
        state = plugin.make_state(owner, edit, "0:123")
        plugin.update_view(owner)
        self.assertFalse(state["manual_input"])
        self.assertEqual(panel.alpha, 0)

    def test_typing_crossfade_moves_switch_from_attach_to_send_slot(self):
        plugin = self.make_plugin(animated=True)
        owner, panel, edit, slot = self.make_owner()
        send = ViewDouble(panel, x=298, width=48)
        owner.sendButton = send
        state = plugin.make_state(owner, edit, "0:123")
        plugin.update_view(owner)
        plugin.show_input(state)
        while AnimatorDouble.pending:
            AnimatorDouble.pending.pop(0)()
            self.assertEqual((panel.scaleX, panel.scaleY), (1.0, 1.0))
        attach_bounds = (214, 8, 246, 40)
        send_bounds = (262, 8, 294, 40)
        for alpha in (1.0, 0.6):
            slot.alpha = alpha
            slot.scaleX = slot.scaleY = 0.5 + alpha / 2
            plugin.update_view(owner)
            self.assertEqual(state["toggle"].bounds, attach_bounds)
            self.assertEqual(edit.params.rightMargin, 88)
        for alpha in (0.49, 0.0):
            slot.alpha = alpha
            plugin.update_view(owner)
            self.assertEqual(state["toggle"].bounds, send_bounds)
            self.assertEqual(state["toggle"].visibility, ViewDouble.VISIBLE)
            self.assertEqual(edit.params.rightMargin, 40)
            self.assertLessEqual(edit.x + edit.width, send_bounds[0])
            # Native margins may grow while the send pill expands; the switch
            # must recapture them instead of fighting the native layout.
            edit.params.rightMargin = 60
            plugin.update_view(owner)
            self.assertEqual(edit.params.rightMargin, 60)
            self.assertLessEqual(edit.x + edit.width, send_bounds[0])
            edit.params.rightMargin = 40
        self.assertEqual((panel.scaleX, panel.scaleY), (1.0, 1.0))
        plugin.toggle_input(state)
        # Restore returns the last natively chosen margin (recaptured when
        # Telegram rewrote it), not a plugin-invented value.
        self.assertEqual(edit.params.rightMargin, 40)

    def test_fast_switches_commit_before_animation_and_restore_touch_targets(self):
        storage = {}
        plugin = self.make_plugin(animated=True, storage=storage)
        owner, _, edit, _ = self.make_owner()
        state = plugin.make_state(owner, edit, "0:123")
        plugin.update_view(owner)
        panel = owner.textFieldContainer
        self.assertEqual(panel.visibility, ViewDouble.INVISIBLE)
        for _ in range(6):
            plugin.show_input(state)
            self.assertTrue(state["manual_input"])
            self.assertEqual(panel.visibility, ViewDouble.VISIBLE)
            self.assertEqual(storage["chat_modes"]["0:123"], "input")
            plugin.toggle_input(state)
            self.assertFalse(state["manual_input"])
            self.assertEqual(panel.visibility, ViewDouble.INVISIBLE)
            self.assertEqual(state["button"].visibility, ViewDouble.VISIBLE)
            self.assertEqual(storage["chat_modes"]["0:123"], "command")
        plugin.remove_view(owner)
        AnimatorDouble.flush()
        self.assertEqual(storage["chat_modes"]["0:123"], "command")
        self.assertEqual(panel.visibility, ViewDouble.VISIBLE)
        self.assertFalse(state["manual_input"])

    def test_predraw_keeps_overlays_correct_in_both_modes(self):
        plugin = self.make_plugin(animated=True)
        owner, _, edit, _ = self.make_owner()
        state = plugin.make_state(owner, edit, "0:123")
        plugin.update_view(owner)
        expected_button = state["button"].bounds
        # Command mode is cheap: only a Telegram side effect that restores the
        # hidden panel without a layout pass gets re-hidden; bounds repairs
        # there belong to the layout hook, not the per-frame path.
        state["panel"].visibility = ViewDouble.VISIBLE
        self.assertTrue(state["position_listener"].onPreDraw())
        self.assertEqual(state["panel"].visibility, ViewDouble.INVISIBLE)
        self.assertEqual(state["button"].bounds, expected_button)
        # Input mode: parent relayouts are repaired before drawing.
        plugin.show_input(state)
        state["toggle"].layout(0, 0, 48, 48)
        self.assertTrue(state["position_listener"].onPreDraw())
        self.assertEqual(state["toggle"].bounds, (214, 8, 246, 40))

        before = state["toggle"].measure_count
        for _ in range(8):
            state["position_listener"].onPreDraw()
        self.assertEqual(state["toggle"].measure_count, before, "unchanged frames should not remeasure")

    def test_release_guards_haptics_and_command_validation(self):
        plugin = self.make_plugin(storage={"haptics": True})
        owner, _, edit, _ = self.make_owner()
        state = plugin.make_state(owner, edit, "0:123")
        plugin.update_view(owner)
        plugin.send_command(state)
        self.assertEqual(state["button"].haptics, 1)
        plugin.get_setting = lambda key, default=None: False if key == "haptics" else None
        plugin.send_command(state)
        self.assertEqual(state["button"].haptics, 1)
        # make_plugin stubs command(); validation needs the real method.
        validator = self.plugin_class()
        validator.logger = plugin.logger
        # Preset selector: default is /rc, index maps to the preset list.
        validator.get_setting = lambda key, default=None: 3 if key == "command_mode" else None
        self.assertEqual(validator.command(), "/lh")
        # Out-of-range and malformed selector values fall back to /rc.
        for bad in (99, -1, "abc", None):
            validator.get_setting = lambda key, default=None, value=bad: value if key == "command_mode" else None
            self.assertEqual(validator.command(), "/rc")
        # Custom mode uses the text field only when it is a valid command.
        custom_index = len(self.namespace["PRESET_COMMANDS"])
        valid_custom, invalid_custom = "/custom_cmd", "custom_cmd"
        validator.get_setting = lambda key, default=None: (custom_index if key == "command_mode" else valid_custom if key == "custom_command" else None)
        self.assertEqual(validator.command(), valid_custom)
        validator.get_setting = lambda key, default=None: (custom_index if key == "command_mode" else invalid_custom if key == "custom_command" else None)
        self.assertEqual(validator.command(), "/rc")

    def test_auto_mode_timer_dialog_and_lifecycle(self):
        storage = {"auto_interval": 1}  # 30 seconds
        plugin = self.make_plugin(storage=storage)
        owner, _, edit, _ = self.make_owner()
        state = plugin.make_state(owner, edit, "0:123")
        # Command mode with auto enabled schedules the first tick.
        plugin.update_view(state["owner"])
        self.assertEqual(len(plugin._auto_scheduled), 1)
        timer = plugin._auto_scheduled[-1]
        self.assertEqual(timer.delay, 30000)
        # Input mode cancels the timer; back to command mode re-arms it.
        plugin.show_input(state)
        self.assertFalse(timer.active)
        plugin.toggle_input(state)
        self.assertEqual(len(plugin._auto_scheduled), 2)
        # Tick sends exactly one command and re-arms itself.
        sent = []
        owner.setCommand = lambda *args: sent.append(args)
        timer2 = plugin._auto_scheduled[-1]
        timer2.callback()
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(plugin._auto_scheduled), 3)
        self.assertEqual(plugin._auto_scheduled[-1].delay, 30000)
        # Disabled interval stops the cycle.
        storage["auto_interval"] = 0
        plugin._auto_scheduled[-1].callback()
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(plugin._auto_scheduled), 3)
        # Chat closed: tick reschedules a short retry instead of sending.
        owner.isShown = lambda: False
        storage["auto_interval"] = 1
        plugin.update_view(owner)
        timers = [token for token in plugin._auto_scheduled if token.active]
        timers[-1].callback()  # tick while the chat is not on screen
        self.assertEqual(len(sent), 1)
        retry = [token for token in plugin._auto_scheduled if token.active and token.delay == 5000]
        self.assertTrue(retry, "closed chat must schedule a 5 s retry")
        # Cleanup cancels the pending timer.
        plugin.remove_view(owner)
        self.assertFalse(plugin._auto_scheduled[-1].active)

    def test_settings_screen_and_long_press_dialog(self):
        # create_settings must build with the strict doubles: an unknown field
        # (e.g. Selector(subtext=...)) raises TypeError exactly like on device.
        plugin = self.make_plugin()
        settings = plugin.create_settings()
        keys = [getattr(item, "key", None) for item in settings]
        self.assertIn("auto_interval", keys)
        self.assertIn("auto_visible_only", keys)
        self.assertIn("all_chats", keys)
        self.assertIn("command_mode", keys)  # existing selector still present
        self.assertIn("custom_command", keys)
        auto_selector = next(item for item in settings if getattr(item, "key", None) == "auto_interval")
        self.assertEqual(len(auto_selector.items), len(self.namespace["AUTO_INTERVALS"]) + 1)

        # Long-press menu: builds the dialog and applies the picked interval.
        owner, _, edit, _ = self.make_owner()
        state = plugin.make_state(owner, edit, "0:123")
        dialogs = []

        def dialog_double(activity):
            return SimpleNamespace(
                set_title=lambda title: None,
                set_items=lambda items, listener: dialogs.append((items, listener)),
                set_negative_button=lambda text, listener: None,
                show=lambda: None, dismiss=lambda: None,
            )

        self.namespace["AlertDialogBuilder"] = dialog_double
        self.namespace["get_last_fragment"] = lambda: SimpleNamespace(
            getParentActivity=lambda: object())

        plugin.set_setting("auto_interval", 1)
        plugin.show_long_press_menu(state)
        self.assertEqual(len(dialogs), 1, "dialog must be constructed")
        items, listener = dialogs[0]
        self.assertEqual(len(items), len(self.namespace["AUTO_INTERVALS"]) + 1)
        self.assertIn("• включено", items[1], "current interval must be marked")
        self.assertNotIn("• включено", items[0])

        listener(None, 0)  # pick "Выключено"
        self.assertEqual(plugin.get_setting("auto_interval"), 0)

        listener(None, 1)  # pick 30 s interval: persists and arms the timer
        self.assertEqual(plugin.get_setting("auto_interval"), 1)
        self.assertTrue(plugin._auto_scheduled, "arming must schedule a tick")

    def test_custom_fraction_delay_is_integer_ms(self):
        # Java runOnUIThread takes a long: fractional seconds must land as int ms.
        storage = {"auto_interval": 2, "auto_custom_seconds": "0.25"}
        plugin = self.make_plugin(storage=storage)
        owner, _, edit, _ = self.make_owner()
        owner.setCommand = lambda *args: None
        state = plugin.make_state(owner, edit, "0:123")
        plugin.update_view(owner)
        timer = plugin._auto_scheduled[-1]
        self.assertEqual(timer.delay, 250)
        self.assertIsInstance(timer.delay, int)
        # Comma input parses too; tick re-arms with integer milliseconds.
        storage["auto_custom_seconds"] = "0,5"
        plugin.auto_tick(state)
        rearm = plugin._auto_scheduled[-1]
        self.assertEqual(rearm.delay, 500)
        self.assertIsInstance(rearm.delay, int)

    def test_interval_uses_command_settings_widget_with_decimal_keyboard_and_text_editing(self):
        plugin = self.make_plugin(storage={"auto_custom_seconds": "1"})
        field = Mock()
        frame = Mock(LayoutParams=self.namespace["FrameLayout"].LayoutParams)
        self.namespace["FrameLayout"] = frame
        input_type = SimpleNamespace(TYPE_CLASS_TEXT=1, TYPE_CLASS_NUMBER=2, TYPE_NUMBER_FLAG_DECIMAL=8192)
        modules = {"org.telegram.ui.Components": SimpleNamespace(EditTextBoldCursor=lambda activity: field),
                   "android.text": SimpleNamespace(InputType=input_type)}
        with patch.dict("sys.modules", modules):
            self.assertIs(plugin._build_custom_field(object()), frame.return_value)
        field.setId.assert_called_once_with(self.namespace["AndroidR"].id.edit)
        self.assertEqual([call.args[0] for call in frame.return_value.addView.call_args_list], [field])
        self.assertNotIn(((False,), {}), field.setShowSoftInputOnFocus.call_args_list)
        field.setInputType.assert_called_once_with(1)
        field.setKeyListener.assert_not_called()
        field.setRawInputType.assert_called_once_with(2 | 8192)
        field.setHorizontallyScrolling.assert_called_once_with(False)
        layout_calls = [call[0] for call in field.method_calls
                        if call[0] in ("setInputType", "setSingleLine", "setHorizontallyScrolling", "setRawInputType")]
        self.assertEqual(layout_calls, ["setInputType", "setSingleLine", "setHorizontallyScrolling", "setRawInputType"])
        field.setFilters.assert_not_called()
        field.setText.assert_called_once_with("1")
        theme = self.namespace["Theme"]
        field.setCursorColor.assert_called_once_with(theme.key_windowBackgroundWhiteInputFieldActivated)
        field.setLineColors.assert_called_once_with(theme.key_windowBackgroundWhiteInputField,
                                                   theme.key_windowBackgroundWhiteInputFieldActivated,
                                                   theme.key_text_RedRegular)
        field.setImportantForContentCapture.assert_called_once_with(ViewDouble.IMPORTANT_FOR_CONTENT_CAPTURE_NO)
        field.setGravity.assert_called_once_with(self.namespace["Gravity"].CENTER)
        field.setBackground.assert_called_once_with(None)
        field.setMinHeight.assert_called_once_with(48)
        field.addTextChangedListener.assert_not_called()
        field.getText.assert_not_called()
        self.assertFalse(plugin._auto_scheduled)

    def test_interval_keyboard_fallback_on_older_android_and_missing_telegram_widget(self):
        plugin = self.make_plugin()
        self.namespace["FrameLayout"] = Mock(LayoutParams=self.namespace["FrameLayout"].LayoutParams)
        for api in (25, 26, 29):
            with self.subTest(api=api):
                self.namespace["Build"].VERSION.SDK_INT = api
                field = Mock()
                del field.setCursorColor  # Plain Android EditText has no Telegram styling methods.
                input_type = SimpleNamespace(TYPE_CLASS_TEXT=1, TYPE_CLASS_NUMBER=2, TYPE_NUMBER_FLAG_DECIMAL=8192)
                modules = {"org.telegram.ui.Components": SimpleNamespace(),
                           "android.widget": SimpleNamespace(EditText=lambda context: field),
                           "android.text": SimpleNamespace(InputType=input_type)}
                with patch.dict("sys.modules", modules):
                    plugin._build_custom_field(object())
                self.assertEqual(field.setImportantForAutofill.call_count, int(api >= 26))
                self.assertEqual(field.setImportantForContentCapture.call_count, int(api >= 29))
                field.setInputType.assert_called_once_with(1)
                field.setHorizontallyScrolling.assert_called_once_with(False)
                field.setRawInputType.assert_called_once_with(2 | 8192)
                field.setBackgroundTintList.assert_called_once_with(self.namespace["Theme"].key_dialogButton)
                field.getText.assert_not_called()

    def test_dialog_error_shows_missing_attribute_even_for_long_java_class_names(self):
        plugin = self.make_plugin()
        error = AttributeError(f"'{('full.package.' * 8)}Example' object has no attribute 'setEditText'")
        self.namespace["get_last_fragment"] = Mock()
        self.namespace["AlertDialogBuilder"] = Mock(side_effect=error)
        show_error = self.namespace["BulletinHelper"].show_error = Mock()
        plugin.logger = Mock()
        plugin.show_custom_input()
        message, = show_error.call_args.args
        self.assertIn(self.namespace["__version__"], message)
        self.assertTrue(message.endswith("has no attribute 'setEditText'"))
        self.assertIsNone(plugin._interval_dialog)

    def test_chat_layout_waits_for_interval_editor_to_close(self):
        plugin = self.make_plugin(storage={"auto_interval": 1})
        owner, panel, _, _ = self.make_owner()
        observer = Mock()
        owner.getViewTreeObserver = lambda: observer
        plugin.update_view(owner)
        state = plugin.states[id(owner)]
        listener = state["position_listener"]
        number, units = Mock(), Mock()
        plugin._show_interval_dialog(number)
        observer.removeOnPreDrawListener.assert_called_once_with(listener)
        self.assertNotIn("position_listener", state)
        plugin._show_interval_dialog(units)
        plugin._dialog_closed(number)
        self.assertEqual(observer.addOnPreDrawListener.call_count, 1)
        self.assertEqual(observer.removeOnPreDrawListener.call_count, 1)
        panel.visibility = ViewDouble.VISIBLE
        with patch.object(owner, "getEditField", wraps=owner.getEditField) as get_edit:
            for _ in range(3):
                plugin.update_view(owner)
                self.assertTrue(listener.onPreDraw())  # a notification already in flight
            get_edit.assert_not_called()
            self.assertIsNone(state["auto_timer"])
        plugin._dialog_closed(units)
        self.assertEqual(observer.addOnPreDrawListener.call_count, 2)
        self.assertIs(observer.addOnPreDrawListener.call_args.args[0], state["position_listener"])
        self.assertEqual(panel.visibility, ViewDouble.INVISIBLE)
        self.assertEqual(state["auto_timer"].delay, 30000)

    def test_interval_editor_dispatches_to_ui_before_creating_any_views(self):
        plugin = self.make_plugin()
        self.namespace["Looper"].myLooper = lambda: "plugins"
        fragment = Mock(return_value=None)
        self.namespace["get_last_fragment"] = fragment
        plugin.show_custom_input()
        fragment.assert_not_called()
        pending, = plugin._auto_scheduled
        self.assertEqual(pending.delay, 0)
        self.namespace["Looper"].myLooper = self.namespace["Looper"].getMainLooper
        pending.callback()
        fragment.assert_called_once_with()

    def test_interval_dialog_dismissal_and_stale_callbacks(self):
        storage = {"auto_interval": 2, "auto_custom_seconds": "0.25"}
        plugin = self.make_plugin(storage=storage)
        owner, _, edit, _ = self.make_owner()
        dialogs, sent = [], []
        owner.setCommand = lambda *args: sent.append(args)
        state = plugin.make_state(owner, edit, "0:123")
        plugin.update_view(owner)
        old_timer = state["auto_timer"]

        def make_dialog(activity):
            native = Mock()
            native.isShowing.return_value = False
            native.findViewById.return_value = field
            dialog = SimpleNamespace(set_title=lambda text: None, create=lambda: None,
                                     show=Mock(side_effect=lambda: setattr(native.isShowing, "return_value", True)),
                                     set_view=Mock(), get_dialog=lambda: native,
                                     set_cancelable=lambda value: None, dismiss=Mock())
            dialog.set_on_dismiss_listener = lambda fn: setattr(dialog, "closed", fn)
            dialog.set_positive_button = lambda text, fn: setattr(dialog, "apply", fn)
            dialog.set_negative_button = lambda text, fn: setattr(dialog, "cancel", fn)
            dialog.set_items = lambda items, fn: setattr(dialog, "pick", fn)
            dialogs.append(dialog)
            return dialog

        self.namespace["AlertDialogBuilder"] = make_dialog
        field = Mock()
        field.getText.return_value = "0,125"
        content = object()
        plugin._build_custom_field = Mock(return_value=content)
        row = next(item for item in plugin.create_settings() if item.text == "Своё время")
        row.on_click(None)
        number = dialogs[-1]
        number.show.assert_called_once_with()
        number.set_view.assert_called_once_with(content)
        field.requestFocus.assert_called_once_with()
        number.get_dialog().getWindow.return_value.setSoftInputMode.assert_called_once_with(5 | 16)
        self.assertFalse(old_timer.active)
        number.closed(number)  # back / touch outside
        field.getText.assert_not_called()
        self.assertEqual(state["auto_timer"].delay, 250)
        plugin.show_long_press_menu(state)
        menu = dialogs[-1]
        menu.pick(menu, self.namespace["CUSTOM_INTERVAL_INDEX"])
        number = dialogs[-1]
        self.assertIsNot(number, menu)
        number.show.assert_called_once_with()
        number.get_dialog().setDismissDialogByButtons.assert_called_once_with(False)
        number.get_dialog().getWindow.return_value.setSoftInputMode.assert_called_once_with(5 | 16)
        field.getText.assert_not_called()
        number.apply(number, -1)
        field.getText.assert_called_once_with()
        units = dialogs[-1]
        units.show.assert_called_once_with()
        number.dismiss.assert_called_once_with()
        units.get_dialog().getWindow.assert_not_called()
        number.closed(number)  # Android delivers dismissal after the next dialog appeared
        old_timer.callback()
        self.assertIs(plugin._interval_dialog, units)
        self.assertIsNone(state["auto_timer"])
        units.closed(units)  # back from units leaves the previous interval intact
        resumed = state["auto_timer"]
        self.assertEqual(resumed.delay, 250)
        old_timer.callback()
        self.assertIs(state["auto_timer"], resumed)
        self.assertFalse(sent)
        resumed.callback()
        self.assertEqual(len(sent), 1)
        self.assertEqual(state["button"].haptics, 1)

        plugin.show_custom_input()
        number = dialogs[-1]
        number.apply(number, -1)
        units = dialogs[-1]
        units.pick(units, 0)
        units.closed(units)
        self.assertEqual(storage["auto_custom_seconds"], "0.125")
        self.assertEqual(state["auto_timer"].delay, 125)
        field.getText.reset_mock()
        plugin.show_custom_input()
        number = dialogs[-1]
        number.cancel(number, -2)
        number.dismiss.assert_called_once_with()
        number.closed(number)
        field.getText.assert_not_called()
        self.assertEqual(storage["auto_custom_seconds"], "")
        self.assertIsNone(state["auto_timer"])
        plugin.show_custom_input()
        plugin.remove_view(owner)  # destruction during editing must not reattach a listener
        self.namespace["get_last_fragment"] = lambda: None
        dialogs[-1].closed(dialogs[-1])
        self.assertNotIn("position_listener", state)
        units.closed(units)
        self.assertFalse(plugin.states)

    def test_unit_preview_matches_saved_interval_and_flags_out_of_range_choices(self):
        cases = (
            (0.5, ["Секунды — каждые 0,5 секунды", "Минуты — каждые 30 секунд", "Часы — каждые 30 минут"],
             ["0.5", "30", "1800"]),
            (0.001, ["Секунды — вне диапазона", "Минуты — каждые 0,06 секунды", "Часы — каждые 3,6 секунды"],
             [None, "0.06", "3.6"]),
            (720, ["Секунды — каждые 12 минут", "Минуты — каждые 12 часов", "Часы — каждые 720 часов"],
             ["720", "43200", "2592000"]),
            (1e308, [label + " — вне диапазона" for label, _ in self.namespace["CUSTOM_UNITS"]], [None] * 3),
        )
        for number, expected_labels, expected_values in cases:
            for index, value in enumerate(expected_values):
                with self.subTest(number=number, index=index):
                    storage = {"auto_interval": 0, "auto_custom_seconds": "5"}
                    plugin = self.make_plugin(storage=storage)
                    dialog = Mock()
                    self.namespace["AlertDialogBuilder"] = Mock(return_value=dialog)
                    self.assertTrue(plugin.show_unit_dialog(object(), number))
                    labels, pick = dialog.set_items.call_args.args
                    self.assertEqual(labels, expected_labels)
                    self.assertEqual(storage, {"auto_interval": 0, "auto_custom_seconds": "5"})
                    pick(dialog, index)
                    if value is None:
                        self.assertEqual(storage, {"auto_interval": 0, "auto_custom_seconds": "5"})
                    else:
                        self.assertEqual(storage, {"auto_interval": self.namespace["CUSTOM_INTERVAL_INDEX"],
                                                   "auto_custom_seconds": value})

    def test_interval_text_is_validated_on_next_and_can_be_corrected_in_place(self):
        plugin = self.make_plugin(storage={"auto_custom_seconds": "5"})
        number_dialog, activity = Mock(), object()
        field = number_dialog.get_dialog.return_value.findViewById.return_value
        plugin._interval_dialog = number_dialog
        plugin.show_unit_dialog = Mock(return_value=True)
        for invalid in ("", "текст", "0", "-1", "0,1.2", "1_2", "1e2", "inf", "NaN"):
            with self.subTest(invalid=invalid):
                field.getText.return_value = invalid
                field.setError.reset_mock()
                plugin._confirm_interval_number(number_dialog, activity)
                field.setError.assert_called_once()
                field.setText.assert_not_called()
                number_dialog.dismiss.assert_not_called()
                plugin.show_unit_dialog.assert_not_called()
                self.assertIs(plugin._interval_dialog, number_dialog)
                self.assertEqual(plugin.custom_seconds(), 5)

        plugin.show_unit_dialog.return_value = False
        field.getText.return_value = " 0.125 "
        plugin._confirm_interval_number(number_dialog, activity)
        plugin.show_unit_dialog.assert_called_once_with(activity, 0.125)
        number_dialog.dismiss.assert_not_called()
        field.getText.return_value = ",25"
        plugin.show_unit_dialog.return_value = True
        plugin._confirm_interval_number(number_dialog, activity)
        plugin.show_unit_dialog.assert_called_with(activity, 0.25)
        number_dialog.dismiss.assert_called_once_with()

    def test_interval_changes_replace_pending_deadline(self):
        storage = {"auto_interval": 1, "auto_custom_seconds": "0.125"}
        plugin = self.make_plugin(storage=storage)
        owner, _, _, _ = self.make_owner()
        plugin.update_view(owner)
        state = plugin.states[id(owner)]
        preset_timer = state["auto_timer"]
        storage["auto_interval"] = 2
        plugin.settings_changed()
        plugin._auto_scheduled[-1].callback()
        custom_timer = state["auto_timer"]
        self.assertFalse(preset_timer.active)
        self.assertEqual(custom_timer.delay, 125)
        plugin.update_view(owner)
        self.assertIs(state["auto_timer"], custom_timer)
        plugin.remove_view(owner)
        custom_timer.callback()
        self.assertIsNone(state["auto_timer"])

    def test_auto_send_checks_foreground_slow_mode_and_attachment(self):
        storage = {"auto_interval": 2, "auto_custom_seconds": "0.125"}
        plugin = self.make_plugin(storage=storage)
        owner, _, _, _ = self.make_owner()
        sent = []
        owner.setCommand = lambda *args: sent.append(args)
        plugin.update_view(owner)
        state = plugin.states[id(owner)]
        fragment = owner.getParentFragment()
        fragment.isPaused = lambda: True
        state["auto_timer"].callback()
        self.assertEqual(state["auto_timer"].delay, 5000)
        fragment.isPaused = lambda: False
        self.namespace["get_last_fragment"] = lambda: object()
        state["auto_timer"].callback()
        self.assertFalse(sent)
        self.namespace["get_last_fragment"] = lambda: fragment
        owner.getSlowModeTimer = lambda: "00:02"
        state["auto_timer"].callback()
        self.assertEqual(state["auto_timer"].delay, 1000)
        self.assertFalse(sent)
        owner.getSlowModeTimer = lambda: None
        owner.isShown = lambda: False
        storage["auto_visible_only"] = False
        plugin.send_command(state)  # manual tap must still require a visible view
        self.assertFalse(sent)
        state["auto_timer"].callback()
        self.assertEqual(len(sent), 1)
        self.assertEqual(state["button"].haptics, 0)
        owner.isAttachedToWindow = lambda: False
        state["auto_timer"].callback()
        self.assertEqual(len(sent), 1)

    def test_chat_overrides_and_changed_recipient(self):
        storage = {"all_chats": False}
        plugin = self.make_plugin(storage=storage)
        del plugin.enabled_here, plugin.chat_key
        owner, _, _, _ = self.make_owner()
        owner.currentAccount, owner.dialog_id = 0, 123
        key = plugin.chat_key(owner)
        for malformed in ([], "broken", {key: "false"}):
            storage["chat_overrides"] = malformed
            self.assertFalse(plugin.enabled_here(key))
        storage.update(chat_overrides={key: True}, auto_interval=1)
        plugin.update_view(owner)
        state = plugin.states[id(owner)]
        timer = state["auto_timer"]
        sent = []
        owner.setCommand = lambda *args: sent.append(args)
        owner.currentAccount = 1
        timer.callback()  # owner reused before the next layout
        self.assertFalse(sent)
        plugin.update_view(owner)
        self.assertNotIn(id(owner), plugin.states)
        self.assertIsNone(state["button"].parent)
        self.assertIsNone(state["auto_timer"])

    def test_partial_overlay_creation_restores_view(self):
        plugin = self.make_plugin()
        owner, panel, edit, _ = self.make_owner()
        panel.setAlpha(0.7)
        attached = []

        def add(view, params):
            if attached:
                raise RuntimeError("second add failed")
            view.parent = owner
            attached.append(view)

        owner.addView = add
        with self.assertRaisesRegex(RuntimeError, "second add failed"):
            plugin.make_state(owner, edit, "0:123")
        self.assertIsNone(attached[0].parent)
        self.assertFalse(plugin.states)
        self.assertEqual(panel.getAlpha(), 0.7)

    def test_custom_seconds_parsing_and_reset(self):
        storage = {"auto_interval": 2}  # custom entry in the test namespace
        plugin = self.make_plugin(storage=storage)
        # Parsing: dot, comma, integer, below-minimum and garbage all handled.
        for raw, expected in (
            ("0.5", 0.5), ("0,25", 0.25), ("2", 2.0), (" 1.5 ", 1.5),
            ("0.04", 0), ("abc", 0), ("", 0), ("-1", 0), ("0", 0),
            ("2592000", 2592000), ("2592001", 0), ("1e308", 0), ("NaN", 0), ("inf", 0),
        ):
            plugin.set_setting("auto_custom_seconds", raw)
            self.assertEqual(plugin.custom_seconds(), expected, f"parse {raw!r}")
        # Label renders the Telegram-style phrase.
        plugin.set_setting("auto_custom_seconds", "0.25")
        self.assertEqual(plugin.custom_interval_label(), "Своё время… • каждые 0.25 секунды")
        plugin.set_setting("auto_custom_seconds", "")
        self.assertIn("не задано", plugin.custom_interval_label())

    def test_interval_phrase_russian_forms(self):
        plugin = self.make_plugin()
        phrases = (
            (0.25, "каждые 0.25 секунды"),
            (1, "каждую секунду"),
            (2, "каждые 2 секунды"),
            (5, "каждые 5 секунд"),
            (11, "каждые 11 секунд"),
            (21, "каждые 21 секунду"),
            (30, "каждые 30 секунд"),
            (60, "каждую минуту"),
            (90, "каждые 1.5 минуты"),
            (120, "каждые 2 минуты"),
            (600, "каждые 10 минут"),
            (3600, "каждый час"),
            (5400, "каждые 1.5 часа"),
            (7200, "каждые 2 часа"),
            (3601, "каждые 3601 секунду"),
            (0.125, "каждые 0.125 секунды"),
        )
        for seconds, expected in phrases:
            self.assertEqual(plugin.interval_phrase(seconds), expected, f"phrase for {seconds}")

    def test_settings_custom_select_opens_input(self):
        plugin = self.make_plugin(storage={})

        def scheduled_names():
            return [getattr(token.callback, "__name__", "") for token in plugin._auto_scheduled]

        # Selecting «Своё время…» always opens the input (value editable again).
        plugin.auto_interval_changed(2)
        self.assertIn("show_custom_input", scheduled_names())
        plugin._auto_scheduled[0].callback()  # runs without a fragment: bulletin, no crash
        # Even with a valid value stored, re-selecting reopens the input for editing.
        plugin.set_setting("auto_custom_seconds", "5")
        plugin.auto_interval_changed(2)
        self.assertEqual(scheduled_names().count("show_custom_input"), 2)
        # Preset selection never opens the dialog.
        plugin.auto_interval_changed(0)
        self.assertEqual(scheduled_names().count("show_custom_input"), 2)


if __name__ == "__main__":
    unittest.main()
