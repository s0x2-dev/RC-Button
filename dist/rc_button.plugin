from android import R as AndroidR
from android.os import Build, Looper
from android.graphics import Typeface
from android.graphics.drawable import GradientDrawable, RippleDrawable
from android.content.res import ColorStateList
from android.view import Gravity, HapticFeedbackConstants, View, ViewTreeObserver, WindowManager
from android.widget import FrameLayout, TextView
from java.lang import System
from java import dynamic_proxy, jarray, jint
from org.telegram.messenger import AndroidUtilities
from org.telegram.ui.ActionBar import Theme
from org.telegram.ui.Components import CubicBezierInterpolator

from android_utils import R, OnClickListener, OnLongClickListener, run_on_ui_thread
from base_plugin import BasePlugin, MenuItemData, MenuItemType, MethodHook
from client_utils import get_last_fragment
from hook_utils import find_class, get_private_field
from ui.alert import AlertDialogBuilder
from ui.bulletin import BulletinHelper
from ui.settings import Header, Input, Selector, Switch, Text

__id__ = "rc_button"
__name__ = "Кнопка /rc"
__description__ = "Кнопка команды вместо поля сообщения. Удерживай для выбора интервала, нажми Aa для обычного ввода."
__author__ = "Local"
__version__ = "2.0.13"
__app_version__ = ">=13.1.1"
__sdk_version__ = ">=1.4.4.3"
__category__ = ["chats", "appearance"]

PRESET_COMMANDS = ("/rc", "/rct", "/fm", "/lh", "/lc", "/tw", "/propose")
CUSTOM_LABEL = "Своя команда…"

# (label, seconds); 0 = disabled. First item is the default.
# A trailing "custom seconds" entry is appended at runtime (see CUSTOM_INTERVAL_INDEX).
AUTO_INTERVALS = (
    ("Выключено", 0),
    ("Каждые 30 секунд", 30),
    ("Каждую минуту", 60),
    ("Каждые 2 минуты", 120),
    ("Каждые 5 минут", 300),
    ("Каждые 10 минут", 600),
    ("Каждые 30 минут", 1800),
)

# Index of the synthetic "custom seconds" entry (len(AUTO_INTERVALS)).
CUSTOM_INTERVAL_INDEX = len(AUTO_INTERVALS)
CUSTOM_INTERVAL_LABEL = "Своё время…"

# Lower bound for the custom interval: 0.05 s keeps the scheduler usable.
MIN_CUSTOM_SECONDS = 0.05
CUSTOM_MAX_SECONDS = 2592000  # 30 дней — верхняя граница разумного

# (label, factor): единицы «Своего времени», выбор после ввода числа.
CUSTOM_UNITS = (
    ("Секунды", 1),
    ("Минуты", 60),
    ("Часы", 3600),
)


class LayoutHook(MethodHook):
    def __init__(self, plugin):
        self.plugin = plugin

    def after_hooked_method(self, param):
        if self.plugin.active:
            self.plugin.update_view(param.thisObject)


class DestroyHook(MethodHook):
    def __init__(self, plugin):
        self.plugin = plugin

    def before_hooked_method(self, param):
        self.plugin.remove_view(param.thisObject)


class ResumeHook(MethodHook):
    def __init__(self, plugin):
        self.plugin = plugin

    def after_hooked_method(self, param):
        if self.plugin.active:
            self.plugin.chat_resumed(param.thisObject)


class InlinePositionListener(dynamic_proxy(ViewTreeObserver.OnPreDrawListener)):
    def __init__(self, plugin, state):
        super().__init__()
        self.plugin, self.state = plugin, state

    def onPreDraw(self):
        # Per-frame work stays cheap: full relayout only in input mode, where
        # animated native controls move the switch. Command mode only verifies
        # that Telegram has not restored the hidden panel without a layout.
        if self.plugin.active:
            self.plugin.predraw(self.state)
        return True


class RcButtonPlugin(BasePlugin):
    _interval_dialog = None

    def on_plugin_load(self):
        self.active = True
        self.states = {}
        enter_class = find_class("org.telegram.ui.Components.ChatActivityEnterView")
        chat_class = find_class("org.telegram.ui.ChatActivity")
        if enter_class is None or chat_class is None:
            raise RuntimeError("Не найдены классы панели чата exteraGram")
        if not self.hook_all_methods(enter_class, "onLayout", LayoutHook(self)):
            raise RuntimeError("Не удалось подключиться к панели чата")
        self.hook_all_methods(enter_class, "onDestroy", DestroyHook(self))
        self.hook_all_methods(chat_class, "onResume", ResumeHook(self))
        self.add_menu_item(MenuItemData(
            menu_type=MenuItemType.CHAT_ACTION_MENU,
            text="Кнопка /rc: включить / выключить здесь",
            icon="msg_bot",
            on_click=self.toggle_chat,
        ))
        run_on_ui_thread(self.refresh_current)

    def on_plugin_unload(self):
        self.active = False
        dialog, self._interval_dialog = self._interval_dialog, None
        states = list(getattr(self, "states", {}).values())
        self.states = {}

        def cleanup():
            if dialog is not None:
                try:
                    dialog.dismiss()
                except Exception:
                    self.logger.exception("Не удалось закрыть окно интервала")
            for state in states:
                try:
                    self.restore(state, remove=True)
                except Exception:
                    self.logger.exception("Не удалось очистить чат при выгрузке")

        run_on_ui_thread(cleanup)

    def create_settings(self):
        custom_seconds = self.custom_seconds()
        return [
            Header(text="Команда"),
            Switch(
                key="all_chats", text="Показывать во всех чатах", default=True,
                subtext="Индивидуальный выбор в меню чата имеет приоритет.",
                on_change=lambda value: self.settings_changed(),
            ),
            Selector(
                key="command_mode", text="Команда кнопки",
                default=list(PRESET_COMMANDS).index("/rc"),
                items=[cmd + (" (по умолчанию)" if cmd == "/rc" else "") for cmd in PRESET_COMMANDS] + [CUSTOM_LABEL],
                on_change=self.command_mode_changed,
            ),
            Input(
                key="custom_command", text="Своя команда", default="/rc",
                subtext="Применяется, когда выше выбрана «Своя команда…». Должна начинаться с «/».",
                on_change=self.command_changed,
            ),
            Switch(
                key="animations", text="Плавные анимации", default=True,
                subtext="Переключение режимов и мягкий отклик кнопки при отправке.",
                on_change=lambda value: self.settings_changed(),
            ),
            Switch(
                key="haptics", text="Вибрация при отправке", default=True,
                subtext="Короткий тактильный отклик при отправке команды, как у штатных кнопок Telegram.",
                on_change=lambda value: self.settings_changed(),
            ),
            Header(text="Авто-режим"),
            Selector(
                key="auto_interval", text="Авто-отправка",
                default=0,
                items=[label for label, _ in AUTO_INTERVALS] + [CUSTOM_INTERVAL_LABEL],
                on_change=self.auto_interval_changed,
            ),
            Text(
                text="Своё время",
                subtext=("Сохранено: " + self.interval_phrase(custom_seconds))
                if custom_seconds
                else "Ввести число и единицы: секунды, минуты или часы",
                on_click=lambda view: self.show_custom_input(),
            ),
            Switch(
                key="auto_visible_only", text="Только пока чат на экране", default=True,
                subtext="При свёрнутом приложении или другом чате отправка приостанавливается и продолжается после возвращения.",
                on_change=lambda value: self.settings_changed(),
            ),
            Text(
                text="Переключение прямо в чате",
                subtext="Aa справа — обычный ввод. Голубая /rc рядом со скрепкой — вернуть кнопку команды. Последний режим запоминается отдельно для каждого чата и аккаунта.",
            ),
        ]

    def settings_changed(self):
        def refresh():
            for state in list(self.states.values()):
                self.cancel_motion(state)
            self.refresh_views()
        run_on_ui_thread(refresh)

    def command(self):
        fallback = list(PRESET_COMMANDS).index("/rc")
        index = self.get_setting("command_mode", fallback)
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = fallback
        if index == len(PRESET_COMMANDS):  # «Своя команда…»
            value = str(self.get_setting("custom_command", "/rc") or "").strip()
            if len(value) >= 2 and value.startswith("/"):
                return value
            return "/rc"
        if not 0 <= index < len(PRESET_COMMANDS):
            index = fallback
        return PRESET_COMMANDS[index]

    def command_mode_changed(self, index):
        if int(index) == len(PRESET_COMMANDS) and not str(self.get_setting("custom_command", "") or "").strip():
            def warn():
                BulletinHelper.show_info("Введи свою команду в поле ниже")
            run_on_ui_thread(warn)
        self.settings_changed()

    def command_changed(self, value):
        text = str(value or "").strip()
        if text and (len(text) < 2 or not text.startswith("/")):
            def warn():
                BulletinHelper.show_info("Команда должна начинаться с «/», например /rc")
            run_on_ui_thread(warn)
        self.settings_changed()

    def auto_interval_changed(self, index):
        try:
            index = int(index)
        except (TypeError, ValueError):
            self.settings_changed()
            return
        if index == CUSTOM_INTERVAL_INDEX:
            # Выбрано «Своё время…» — всегда открываем окно ввода,
            # даже если значение уже сохранено (его можно поменять).
            run_on_ui_thread(self.show_custom_input)
        self.settings_changed()

    # ── Авто-режим ────────────────────────────────────────────────────────

    def auto_seconds(self):
        try:
            index = int(self.get_setting("auto_interval", 0))
        except (TypeError, ValueError):
            return 0
        if index == CUSTOM_INTERVAL_INDEX:  # «Своё время…»
            return self.custom_seconds()
        if not 0 <= index < len(AUTO_INTERVALS):
            return 0
        return AUTO_INTERVALS[index][1]

    def custom_seconds(self):
        """Дробное время (0.5, 0,25) из поля «Своё время…»; 0 = не задано."""
        raw = str(self.get_setting("auto_custom_seconds", "") or "").strip().replace(",", ".")
        if not raw:
            return 0
        try:
            value = float(raw)
        except ValueError:
            return 0
        if not MIN_CUSTOM_SECONDS <= value <= CUSTOM_MAX_SECONDS:
            return 0
        return round(value * 1000) / 1000

    def custom_interval_label(self):
        seconds = self.custom_seconds()
        if seconds:
            return CUSTOM_INTERVAL_LABEL + " • " + self.interval_phrase(seconds)
        return CUSTOM_INTERVAL_LABEL + " (не задано)"

    def format_seconds(self, seconds):
        return str(seconds).removesuffix(".0")

    def interval_phrase(self, seconds):
        """«каждые 30 секунд» / «каждую минуту» / «каждые 1.5 часа»."""
        # Use a larger unit only when it can express the exact delay in at most three decimals.
        millis = round(seconds * 1000)
        if seconds >= 3600 and millis % 3600 == 0:
            value, forms, single = (millis // 3600) / 1000, ("час", "часа", "часов"), "каждый час"
        elif seconds >= 60 and millis % 60 == 0:
            value, forms, single = (millis // 60) / 1000, ("минуту", "минуты", "минут"), "каждую минуту"
        else:
            value, forms, single = seconds, ("секунду", "секунды", "секунд"), "каждую секунду"
        if value == 1:
            return single
        return "каждые " + self.format_seconds(value) + " " + self._plural_form(value, forms)

    def _plural_form(self, value, forms):
        if value != int(value):
            return forms[1]  # дробные: «1.5 минуты»
        n = int(value)
        if n % 10 == 1 and n % 100 != 11:
            return forms[0]
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return forms[1]
        return forms[2]

    def _schedule_auto_tick(self, state, delay_seconds):
        timer = state.get("auto_timer")
        if timer is not None:
            timer.cancel()
        # Java runOnUIThread принимает long: дробные секунды округляем в int мс.
        delay_ms = max(50, int(round(delay_seconds * 1000)))

        def fire():
            if state.get("auto_timer") is pending:
                self.auto_tick(state)

        pending = run_on_ui_thread(fire, delay_ms)
        state["auto_timer"] = pending

    def auto_tick(self, state):
        state["auto_timer"] = None
        if (not self.active or self._interval_dialog is not None or not state["hidden"]
                or state["manual_input"] or not self.is_current_state(state)):
            return
        seconds = self.auto_seconds()
        if seconds != state.get("auto_interval_seconds") or not seconds:
            self.arm_auto(state)
            return
        owner = state["owner"]
        # Invalid imported values must not opt the user into background sending.
        visible_only = self.get_setting("auto_visible_only", True) not in (False, 0)
        on_screen = self.chat_on_screen(owner)
        if not owner.isAttachedToWindow() or (visible_only and not on_screen):
            self._schedule_auto_tick(state, 5)
            return
        if owner.getSlowModeTimer() is not None:
            self._schedule_auto_tick(state, max(1, seconds))
            return
        if self.send_command(state, background=not on_screen):
            self.arm_auto(state)
        elif self.active and self.is_current_state(state) and state["hidden"] and self._interval_dialog is None:
            self._schedule_auto_tick(state, max(5, seconds))

    def is_current_state(self, state):
        return self.states.get(int(System.identityHashCode(state["owner"]))) is state

    @staticmethod
    def chat_on_screen(owner):
        fragment = owner.getParentFragment()
        return (owner.isShown() and owner.getWindowVisibility() == View.VISIBLE
                and fragment is not None and not fragment.isPaused()
                and fragment == get_last_fragment())

    def chat_key(self, owner):
        account = get_private_field(owner, "currentAccount")
        dialog = get_private_field(owner, "dialog_id")
        if account is None or dialog is None or int(dialog) == 0:
            return None
        return f"{int(account)}:{int(dialog)}"

    def enabled_here(self, key):
        if key is None:
            return False
        overrides = self.get_setting("chat_overrides", {})
        if not isinstance(overrides, dict):
            return False
        enabled = overrides[key] if key in overrides else self.get_setting("all_chats", True)
        return isinstance(enabled, (bool, int)) and enabled == 1

    def preferred_input(self, key):
        modes = self.get_setting("chat_modes", {})
        return isinstance(modes, dict) and modes.get(key) == "input"

    def remember_mode(self, state):
        try:
            modes = dict(self.get_setting("chat_modes", {}) or {})
            mode = "input" if state["manual_input"] else "command"
            if modes.get(state["key"]) != mode:
                modes[state["key"]] = mode
                self.set_setting("chat_modes", modes)
        except Exception:
            self.logger.exception("Не удалось сохранить режим ввода")

    def toggle_chat(self, context):
        def toggle():
            try:
                fragment = context.get("fragment") or get_last_fragment()
                owner = fragment.getChatActivityEnterView()
                key = self.chat_key(owner)
                if key is None:
                    return
                enabled = not self.enabled_here(key)
                stored = self.get_setting("chat_overrides", {})
                overrides = dict(stored) if isinstance(stored, dict) else {}
                overrides[key] = enabled
                self.set_setting("chat_overrides", overrides)
                self.update_view(owner)
                BulletinHelper.show_info("Кнопка /rc включена" if enabled else "Обычный ввод включён")
            except Exception:
                self.logger.exception("Не удалось переключить кнопку в чате")

        run_on_ui_thread(toggle)

    def refresh_current(self):
        if not self.active:
            return
        try:
            fragment = get_last_fragment()
            if fragment is not None and str(fragment.getClass().getName()).startswith("org.telegram.ui.ChatActivity"):
                owner = fragment.getChatActivityEnterView()
                if owner is not None:
                    self.update_view(owner)
        except Exception:
            self.logger.exception("Не удалось обновить открытую панель чата")

    def chat_resumed(self, fragment):
        try:
            owner = fragment.getChatActivityEnterView()
            if owner is None:
                return
            self.update_view(owner)
        except Exception:
            self.logger.exception("Не удалось обновить кнопку после открытия чата")

    def refresh_views(self):
        if not self.active:
            return
        for state in list(self.states.values()):
            self.update_view(state["owner"])
        self.refresh_current()

    def make_state(self, owner, edit, key):
        button = TextView(owner.getContext())
        button.setGravity(Gravity.CENTER)
        button.setTextSize(18)
        button.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL))
        button.setSingleLine(True)
        button.setPadding(AndroidUtilities.dp(16), 0, AndroidUtilities.dp(16), 0)
        button.setVisibility(View.GONE)
        panel = get_private_field(owner, "textFieldContainer")
        if panel is None:
            raise RuntimeError("Не найден контейнер нижней панели")
        state = {
            "owner": owner, "edit": edit, "button": button, "panel": panel,
            "key": key, "manual_input": self.preferred_input(key), "hidden": False,
        }
        toggle = TextView(owner.getContext())
        toggle.setGravity(Gravity.CENTER)
        toggle.setTextSize(14)
        toggle.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL))
        toggle.setSingleLine(True)
        toggle.setIncludeFontPadding(False)
        toggle.setPadding(0, 0, 0, 0)
        toggle.setVisibility(View.GONE)
        toggle.setOnClickListener(OnClickListener(lambda view: self.toggle_input(state)))
        state["toggle"] = toggle
        button.setOnClickListener(OnClickListener(lambda view: self.send_command(state)))
        button.setOnLongClickListener(OnLongClickListener(lambda view: self.show_long_press_menu(state)))
        # Keep the overlay outside the native input panel: its bot-menu touch
        # dispatcher and animated margins must not affect the command button.
        try:
            owner.addView(button, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, AndroidUtilities.dp(48), Gravity.BOTTOM,
            ))
            owner.addView(toggle, FrameLayout.LayoutParams(
                AndroidUtilities.dp(48), AndroidUtilities.dp(48), Gravity.BOTTOM,
            ))
            self._set_position_tracking(state, True)
        except Exception:
            self.restore(state, remove=True)
            raise
        self.states[int(System.identityHashCode(owner))] = state
        return state

    def _set_position_tracking(self, state, enabled):
        listener = state.get("position_listener")
        if enabled == (listener is not None):
            return
        observer = state["owner"].getViewTreeObserver()
        if enabled:
            listener = InlinePositionListener(self, state)
            observer.addOnPreDrawListener(listener)
            state["position_listener"] = listener
        else:
            if observer.isAlive():
                observer.removeOnPreDrawListener(listener)
            state.pop("position_listener", None)

    def update_view(self, owner):
        # IME resizing can lay out the chat behind the modal. Reconcile it on dismiss.
        if self._interval_dialog is not None:
            return
        identity = int(System.identityHashCode(owner))
        state = self.states.get(identity)
        try:
            edit = owner.getEditField()
            key = self.chat_key(owner)
            if state and (state["edit"] != edit or state["key"] != key):
                self.remove_view(owner)
                state = None
            if edit is None or edit.getParent() is None:
                if state:
                    self.remove_view(owner)
                return
            if not self.enabled_here(key):
                if state:
                    self.remove_view(owner)
                return
            if state is None:
                state = self.make_state(owner, edit, key)
            audio_preview = get_private_field(owner, "recordedAudioPanel")
            rich_preview = get_private_field(owner, "richDraftPreview")
            if (owner.isEditingMessage()
                    or owner.isRecordingAudioVideo() or owner.isInScheduleMode()
                    or edit.getVisibility() != View.VISIBLE or not edit.isEnabled()
                    or edit.getWidth() <= 0 or edit.getHeight() <= 0
                    or (audio_preview is not None and audio_preview.getVisibility() == View.VISIBLE)
                    or (rich_preview is not None and rich_preview.getVisibility() == View.VISIBLE)
                    or get_private_field(owner, "editingBusinessLink") is not None):
                self.restore(state)
                return

            if state["manual_input"]:
                self.restore(state, keep_inline=True)
                self.show_inline_toggle(state)
                return

            button = state["button"]
            command = self.command()
            if str(button.getText()) != command:
                button.setText(command)
                button.setContentDescription("Отправить " + command + ". Удерживать: интервал авто-отправки")
            self.style_controls(state)
            if not state["hidden"]:
                state["focusable"] = edit.isFocusable()
                state["touch_focusable"] = edit.isFocusableInTouchMode()
                panel = state["panel"]
                state["panel_alpha"] = panel.getAlpha()
                state["panel_visibility"] = panel.getVisibility()
                state["panel_accessibility"] = panel.getImportantForAccessibility()
                state["hidden"] = True
                edit.clearFocus()
                edit.setFocusable(False)
                panel.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS)
                owner.closeKeyboard()
            # Preserve native measurements while hiding the whole input row.
            # The replacement spans the row, including menu/emoji/mic space.
            panel = state["panel"]
            # Alpha alone leaves native emoji/menu buttons touchable underneath.
            # INVISIBLE keeps native measurements but removes their hit targets.
            if panel.getVisibility() != View.INVISIBLE:
                panel.setVisibility(View.INVISIBLE)
            if panel.getAlpha() != 0.0:
                panel.setAlpha(0.0)
            if button.getVisibility() != View.VISIBLE:
                button.setVisibility(View.VISIBLE)
            # The parent already draws the client's glass island, including its
            # outer margins. Only replace its contents, not its background.
            # Same 32 dp height and 8 dp vertical inset as BotCommandsMenuView.
            inset = AndroidUtilities.dp(8)
            gap = AndroidUtilities.dp(8)
            height = min(AndroidUtilities.dp(32), max(1, panel.getHeight() - inset * 2))
            top = panel.getTop() + (panel.getHeight() - height) // 2
            right = owner.getWidth() - inset
            self.place(button, inset, top, max(1, right - height - gap - inset), height)
            toggle = state["toggle"]
            if str(toggle.getText()) != "Aa":
                toggle.setText("Aa")
                toggle.setContentDescription("Открыть обычное поле сообщения")
            if toggle.getVisibility() != View.VISIBLE:
                toggle.setVisibility(View.VISIBLE)
            self.place(toggle, right - height, top, height, height)
            for control in (button, toggle):
                control.setTranslationY(panel.getTranslationY())
            # Auto-send timer lives only while the big command button is shown.
            self.arm_auto(state)
        except Exception:
            if state:
                self.restore(state)
            if not getattr(self, "layout_error_logged", False):
                self.layout_error_logged = True
                self.logger.exception("Ошибка создания кнопки /rc")

    def predraw(self, state):
        if self._interval_dialog is not None:
            return
        owner = state["owner"]
        if state["manual_input"]:
            self.update_view(owner)
            return
        # Command mode is static between layout passes; only react if Telegram
        # restored the hidden panel without a layout pass.
        if state.get("hidden"):
            panel = state["panel"]
            if (panel.getVisibility() != View.INVISIBLE
                    or panel.getAlpha() != 0.0
                    or state["button"].getVisibility() != View.VISIBLE):
                self.update_view(owner)

    @staticmethod
    def place(view, left, top, width, height):
        if (not view.isLayoutRequested() and view.getLeft() == left and view.getTop() == top
                and view.getWidth() == width and view.getHeight() == height):
            return
        view.measure(
            View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY),
        )
        view.layout(left, top, left + width, top + height)

    def style_controls(self, state):
        owner = state["owner"]
        accent = int(owner.getThemedColor(Theme.key_chat_messagePanelSend))
        text = int(owner.getThemedColor(Theme.key_chat_messagePanelVoicePressed))
        selector = int(owner.getThemedColor(Theme.key_listSelector))
        inline = bool(state["manual_input"])
        if state.get("colors") == (accent, text, selector, inline):
            return
        state["button"].setTextColor(text)
        state["button"].setBackground(Theme.createSimpleSelectorRoundRectDrawable(
            AndroidUtilities.dp(16), accent, 0x26FFFFFF,
        ))
        state["toggle"].setTextColor(text if inline else accent)
        if inline:
            background = Theme.createSimpleSelectorRoundRectDrawable(
                AndroidUtilities.dp(16), accent, 0x26FFFFFF,
            )
        else:
            outline = GradientDrawable()
            outline.setColor(0)
            outline.setCornerRadius(float(AndroidUtilities.dp(16)))
            outline.setStroke(AndroidUtilities.dp(1), accent)
            mask = Theme.createRoundRectDrawable(AndroidUtilities.dp(16), -1)
            background = RippleDrawable(ColorStateList.valueOf(selector), outline, mask)
        state["toggle"].setBackground(background)
        state["colors"] = (accent, text, selector, inline)

    def show_inline_toggle(self, state):
        owner = state["owner"]
        edit = state["edit"]
        size = AndroidUtilities.dp(32)
        gap = AndroidUtilities.dp(4)
        origin, position = getattr(self, "_coord_buffers", None) or self._new_coord_buffers()
        owner.getLocationInWindow(origin)
        edit_left, _, _, _ = self.relative_bounds(origin, position, edit)
        anchor = self.trailing_anchor(owner)
        if anchor is None or not anchor.isShown():
            self.restore(state)
            return
        anchor_left, anchor_top, anchor_right, anchor_bottom = self.relative_bounds(origin, position, anchor, unscaled=True)
        # sendButton/sendButtonContainer are 100 dp wide with a right-aligned
        # 48 dp action slot; attachButton already occupies exactly 48 dp.
        anchor_left = max(anchor_left, anchor_right - AndroidUtilities.dp(48))
        # Other native trailing controls (scheduled messages, bot keyboard) also
        # own their hit areas. Put the switch before the whole visible cluster.
        for name in ("botButton", "scheduledButton", "notifyButton"):
            control = get_private_field(owner, name)
            if control is not None and control.isShown() and control.getAlpha() > 0.1:
                left, top, _, bottom = self.relative_bounds(origin, position, control)
                if left > edit_left and bottom > anchor_top and top < anchor_bottom:
                    anchor_left = min(anchor_left, left)
        left = anchor_left - gap - size
        top = round((anchor_top + anchor_bottom - size) / 2)
        self.adapt_menu(state, left - edit_left)
        if left - edit_left < AndroidUtilities.dp(24):
            self.restore(state)
            return
        self.style_controls(state)
        # Shrink the actual field, not its padding: Telegram's custom hint is
        # measured separately and can ignore the normal TextView text padding.
        params = edit.getLayoutParams()
        current = int(params.rightMargin)
        if not state.get("inline") or current != state.get("reserved_margin"):
            state["native_margin"] = current
        _, _, parent_right, _ = self.relative_bounds(origin, position, edit.getParent())
        wanted = max(state["native_margin"], parent_right - left + gap)
        state["reserved_margin"] = wanted
        if current != wanted:
            params.rightMargin = wanted
            edit.setLayoutParams(params)
        state["inline"] = True
        toggle = state["toggle"]
        if str(toggle.getText()) != "/rc":
            toggle.setText("/rc")
            toggle.setContentDescription("Вернуть большую кнопку команды")
        toggle.setTranslationY(0.0)
        if toggle.getVisibility() != View.VISIBLE:
            toggle.setVisibility(View.VISIBLE)
        previous_left = state.get("toggle_left")
        new_left = int(left)
        delta = None if previous_left is None else previous_left - new_left
        if (delta is not None and abs(delta) >= AndroidUtilities.dp(8)
                and self.get_setting("animations", True)):
            # Slot changes (paperclip -> send) slide instead of teleporting.
            toggle.setTranslationX(float(delta))
            toggle.animate().translationX(0.0).setDuration(150).setInterpolator(CubicBezierInterpolator.EASE_OUT_QUINT).start()
        elif delta:
            # Small drift tracks native animations directly, without restarts.
            toggle.setTranslationX(0.0)
        self.place(toggle, new_left, int(top), size, size)
        state["toggle_left"] = new_left

    @staticmethod
    def trailing_anchor(owner):
        # Telegram treats the attachment as gone below 0.5 alpha: attachButton
        # itself drops touches there and crossfades into the send button.
        # Deciding by visibility alone pinned the switch to the vacated
        # paperclip slot while typing, leaving a dead gap before send.
        attach = get_private_field(owner, "attachButton")
        if (attach is not None and attach.getVisibility() == View.VISIBLE
                and attach.getWidth() > 0 and attach.getAlpha() > 0.5):
            return attach
        for name in ("sendButton", "audioVideoButtonContainer", "sendButtonContainer"):
            control = get_private_field(owner, name)
            if control is not None and control.getVisibility() == View.VISIBLE and control.getWidth() > 0:
                return control
        return None

    def adapt_menu(self, state, available):
        menu = get_private_field(state["owner"], "botCommandsMenuButton")
        if menu is None or not menu.isShown():
            return
        # Measure a useful input width using the current font/scale. Hysteresis
        # keeps the menu stable when its own collapse frees additional space.
        minimum = max(AndroidUtilities.dp(96), int(state["edit"].getPaint().measureText("Сообщение")) + AndroidUtilities.dp(12))
        if state.get("compact_menu"):
            reclaimed = state["menu_expanded_width"] - AndroidUtilities.dp(40)
            if available - reclaimed > minimum + AndroidUtilities.dp(24):
                self.restore_menu(state)
            elif bool(get_private_field(menu, "expanded")):
                menu.setExpanded(False, False)
        elif available < minimum and bool(get_private_field(menu, "expanded")):
            state["compact_menu"] = menu
            state["menu_expanded_width"] = menu.getWidth()
            menu.setExpanded(False, False)

    @staticmethod
    def restore_menu(state):
        menu = state.pop("compact_menu", None)
        if menu is not None:
            menu.setExpanded(True, False)

    @staticmethod
    def relative_bounds(origin, position, view, unscaled=False):
        if unscaled and view.getParent() is not None:
            view.getParent().getLocationInWindow(position)
            left = round(position[0] - origin[0] + view.getLeft() + view.getTranslationX())
            top = round(position[1] - origin[1] + view.getTop() + view.getTranslationY())
        else:
            view.getLocationInWindow(position)
            left, top = int(position[0] - origin[0]), int(position[1] - origin[1])
        return left, top, left + view.getWidth(), top + view.getHeight()

    def _new_coord_buffers(self):
        self._coord_buffers = (jarray(jint)(2), jarray(jint)(2))
        return self._coord_buffers

    def toggle_input(self, state):
        self.switch_mode(state, not state["manual_input"])

    def cancel_motion(self, state):
        state["motion_id"] = state.get("motion_id", 0) + 1
        for control in (state["button"], state["toggle"]):
            control.animate().withEndAction(None).cancel()
            control.setScaleX(1.0)
            control.setScaleY(1.0)
            control.setAlpha(1.0)
        state["toggle"].setTranslationX(0.0)
        if state.pop("panel_fading", False):
            state["panel"].animate().withEndAction(None).cancel()
            state["panel"].setAlpha(state["panel_alpha"])

    def switch_mode(self, state, manual_input):
        if (not self.active or state["manual_input"] == manual_input
                or self.states.get(int(System.identityHashCode(state["owner"]))) is not state):
            return
        animated = bool(self.get_setting("animations", True))
        # Commit hit targets and mode immediately; animation is only decoration.
        # Waiting for a fade-out drops fast taps and leaves stale overlay bounds.
        self.restore(state)
        state["manual_input"] = manual_input
        self.remember_mode(state)
        self.update_view(state["owner"])
        state["owner"].requestLayout()
        if manual_input:
            state["edit"].requestFocus()
            AndroidUtilities.showKeyboard(state["edit"])
        if animated:
            incoming = state["panel"] if manual_input else state["button"]
            for control in (incoming, state["toggle"]):
                if control.getVisibility() != View.VISIBLE:
                    continue
                target_alpha = state.get("panel_alpha", 1.0) if control == state["panel"] else 1.0
                control.setAlpha(0.35)
                animation = control.animate().alpha(target_alpha).setDuration(160)
                animation.setInterpolator(CubicBezierInterpolator.EASE_OUT_QUINT)
                if control == state["panel"]:
                    state["panel_fading"] = True

                    def panel_fade_finished():
                        state.pop("panel_fading", None)

                    animation.withEndAction(R(panel_fade_finished))
                animation.start()

    def send_feedback(self, state):
        if not self.get_setting("animations", True):
            return
        button = state["button"]
        motion_id = state.get("motion_id", 0)

        def release():
            if self.active and state.get("motion_id", 0) == motion_id:
                button.animate().scaleX(1.0).scaleY(1.0).setDuration(150).setInterpolator(CubicBezierInterpolator.EASE_OUT_QUINT).start()

        button.animate().withEndAction(None).cancel()
        button.animate().scaleX(0.975).scaleY(0.975).setDuration(65).withEndAction(R(release)).start()

    def send_command(self, state, background=False):
        if not self.active or not state["hidden"] or not self.is_current_state(state):
            return False
        try:
            owner = state["owner"]
            key = self.chat_key(owner)
            if (key != state["key"] or not self.enabled_here(key)
                    or state["manual_input"] or owner.isEditingMessage()
                    or owner.isRecordingAudioVideo() or owner.isInScheduleMode()
                    or not state["edit"].isEnabled() or not owner.isAttachedToWindow()
                    or (not background and not owner.isShown())):
                return False
            # Native bot-command path preserves account, topic, reply and slow-mode handling.
            owner.setCommand(None, self.command(), False, False)
        except Exception:
            self.logger.exception("Не удалось отправить команду")
            BulletinHelper.show_error("Не удалось отправить команду. Проверь журнал плагина.")
            return False
        if not background:
            try:
                if self.get_setting("haptics", True):
                    state["button"].performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
                self.send_feedback(state)
            except Exception:
                self.logger.exception("Не удалось показать отклик кнопки")
        return True

    def show_input(self, state):
        self.switch_mode(state, True)
        return True

    def show_long_press_menu(self, state):
        current_fragment = get_last_fragment()
        activity = current_fragment.getParentActivity() if current_fragment else None
        if activity is None:
            self.show_input(state)
            return True
        current_index = self.get_setting("auto_interval", 0)
        try:
            current_index = int(current_index)
        except (TypeError, ValueError):
            current_index = 0

        def pick(builder, which):
            if not self.active or not self.is_current_state(state):
                return
            which = int(which)  # Java Integer → Python int: raw == can fail
            if which == CUSTOM_INTERVAL_INDEX:
                if builder is not None:
                    builder.dismiss()
                self.show_custom_input()
                return
            if not 0 <= which < len(AUTO_INTERVALS):
                return
            try:
                self.set_setting("auto_interval", which, reload_settings=True)
            except Exception:
                self.logger.exception("Не удалось сохранить интервал")
                BulletinHelper.show_error("Не удалось сохранить интервал")
                return
            self.settings_changed()
            label = AUTO_INTERVALS[which][0]
            if self.auto_seconds():
                BulletinHelper.show_success("Авто-отправка: " + label)
                self.arm_auto(state)
            else:
                self.cancel_auto(state)
                BulletinHelper.show_info("Авто-отправка выключена")
            if builder is not None:
                builder.dismiss()

        try:
            dialog = AlertDialogBuilder(activity)
            dialog.set_title("Авто-отправка " + self.command() + " · общий интервал")
            items = [label + (" • включено" if i == current_index and seconds else "")
                     for i, (label, seconds) in enumerate(AUTO_INTERVALS)]
            custom_label = self.custom_interval_label()
            if current_index == CUSTOM_INTERVAL_INDEX and self.custom_seconds():
                custom_label += " • включено"
            items.append(custom_label)
            dialog.set_items(items, pick)
            dialog.set_negative_button("Отмена", lambda builder, which: builder.dismiss())
            dialog.show()
        except Exception:
            self.logger.exception("Не удалось открыть меню авто-отправки")
            self.show_input(state)
        return True

    def arm_auto(self, state):
        if (not self.active or self._interval_dialog is not None or not state["hidden"]
                or state["manual_input"] or not self.is_current_state(state)):
            self.cancel_auto(state)
            return
        seconds = self.auto_seconds()
        if not seconds:
            self.cancel_auto(state)
        elif state.get("auto_timer") is None or state.get("auto_interval_seconds") != seconds:
            state["auto_interval_seconds"] = seconds
            self._schedule_auto_tick(state, seconds)

    def show_custom_input(self):
        """Диалог «Своё время…»: число, затем выбор единиц (сек/мин/часы)."""
        if Looper.myLooper() != Looper.getMainLooper():
            run_on_ui_thread(self.show_custom_input)
            return
        if not self.active or self._interval_dialog is not None:
            return
        current_fragment = get_last_fragment()
        activity = current_fragment.getParentActivity() if current_fragment else None
        if activity is None:
            BulletinHelper.show_error("Не удалось открыть ввод времени")
            return

        def confirm(builder, which):
            if self.active and self._interval_dialog is builder:
                self._confirm_interval_number(builder, activity)

        def reset(builder, which):
            if self.active and self._interval_dialog is builder:
                try:
                    self.cancel_custom_interval()
                    builder.dismiss()
                except Exception:
                    self.logger.exception("Не удалось сбросить интервал")
                    BulletinHelper.show_error("Не удалось сбросить интервал")

        try:
            dialog = AlertDialogBuilder(activity)
            dialog.set_title("Своё время")
            dialog.set_view(self._build_custom_field(activity))
            dialog.set_positive_button("Далее", confirm)
            dialog.set_negative_button("Сбросить", reset)
            native_dialog = self._show_interval_dialog(dialog, dismiss_by_buttons=False)
        except Exception as error:
            self.logger.exception(f"Своё время {__version__}: не удалось открыть ввод числа")
            BulletinHelper.show_error(f"Ввод числа ({__version__}): " + self._error_text(error))
            return

        try:
            # Telegram sets the window's soft-input mode in onCreate. Set ours after show(),
            # before the first window focus, so Android opens the IME for this dialog only.
            native_dialog.findViewById(AndroidR.id.edit).requestFocus()
            params = WindowManager.LayoutParams
            native_dialog.getWindow().setSoftInputMode(params.SOFT_INPUT_STATE_ALWAYS_VISIBLE
                                                       | params.SOFT_INPUT_ADJUST_RESIZE)
        except Exception:
            # Tapping the editable field still opens the IME normally.
            self.logger.exception(f"Своё время {__version__}: не удалось автоматически открыть клавиатуру")

    def _confirm_interval_number(self, builder, activity):
        try:
            field = builder.get_dialog().findViewById(AndroidR.id.edit)
            raw = str(field.getText()).strip().replace(",", ".")
        except Exception as error:
            self.logger.exception(f"Своё время {__version__}: не удалось прочитать введённое число")
            BulletinHelper.show_error(f"Чтение числа ({__version__}): " + self._error_text(error))
            return
        number = float(raw) if raw.replace(".", "", 1).isdecimal() else 0
        if not 0 < number < float("inf"):
            field.setError("Введи положительное число, например 0,5 или 90")
            return
        if self.show_unit_dialog(activity, number):
            builder.dismiss()

    def _show_interval_dialog(self, dialog, *, dismiss_by_buttons=True):
        dialog.set_on_dismiss_listener(self._dialog_closed)
        dialog.create()
        if not dismiss_by_buttons:
            dialog.get_dialog().setDismissDialogByButtons(False)
        dialog.set_cancelable(True)
        dialog.show()
        native_dialog = dialog.get_dialog()
        if native_dialog is None or not native_dialog.isShowing():
            raise RuntimeError("Окно интервала не показано")
        self._interval_dialog = dialog
        for state in self.states.values():
            self.cancel_auto(state)
            self._set_position_tracking(state, False)
        return native_dialog

    def _dialog_closed(self, dialog):
        # Dismissal of the number field may arrive after the units dialog opens.
        if self._interval_dialog is dialog:
            self._interval_dialog = None
            if self.active:
                for state in self.states.values():
                    self._set_position_tracking(state, True)
                self.refresh_views()

    def _build_custom_field(self, context):
        from android.text import InputType

        # exteraGram's own settings editor uses this widget; it opts out of Android autofill.
        try:
            from org.telegram.ui.Components import EditTextBoldCursor
        except ImportError:
            from android.widget import EditText
            field = EditText(context)
            if Build.VERSION.SDK_INT >= 26:
                field.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO)
        else:
            field = EditTextBoldCursor(context)
        if Build.VERSION.SDK_INT >= 29:
            # An interval is transient. Don't enqueue system content-capture updates as it changes.
            field.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO)
        field.setId(AndroidR.id.edit)
        # Keep the settings widget's text editor. Only advertise a decimal keypad to the IME:
        # setInputType(NUMBER) would also install a locale-specific DigitsKeyListener.
        field.setInputType(InputType.TYPE_CLASS_TEXT)
        field.setSingleLine(True)
        # Single-line mode lays text out on a very wide scrolling line. Center the
        # digits within the actual field so drawing them doesn't need a scroll offset.
        field.setHorizontallyScrolling(False)
        field.setRawInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL)
        stored = str(self.get_setting("auto_custom_seconds", "") or "")
        field.setText(stored)
        field.setTextSize(18)
        field.setGravity(Gravity.CENTER)
        field.setHint("Например 0.5 или 90")
        field.setTextColor(Theme.getColor(Theme.key_dialogTextBlack))
        field.setHintTextColor(Theme.getColor(Theme.key_dialogTextGray2))
        try:
            # Match the cursor and underline drawn by the «Своя команда» settings widget.
            active_color = Theme.getColor(Theme.key_windowBackgroundWhiteInputFieldActivated)
            field.setCursorColor(active_color)
            field.setLineColors(Theme.getColor(Theme.key_windowBackgroundWhiteInputField), active_color,
                                Theme.getColor(Theme.key_text_RedRegular))
            field.lineYFix = True
            field.setBackground(None)
            padding = AndroidUtilities.dp(6)
            field.setPadding(0, padding, 0, padding)
        except AttributeError:
            field.setBackgroundTintList(ColorStateList.valueOf(Theme.getColor(Theme.key_dialogButton)))
        field.setSelection(field.length())

        content = FrameLayout(context)
        inset = AndroidUtilities.dp(24)
        content.setPadding(inset, 0, inset, AndroidUtilities.dp(10))
        field.setMinHeight(AndroidUtilities.dp(48))
        content.addView(field, FrameLayout.LayoutParams(-1, -2))
        return content

    def _error_text(self, error):
        message = str(error).strip() or "неизвестная ошибка"
        return message if len(message) <= 90 else "…" + message[-89:]

    def cancel_custom_interval(self):
        try:
            mode = int(self.get_setting("auto_interval", 0))
        except (TypeError, ValueError):
            mode = 0
        if mode == CUSTOM_INTERVAL_INDEX:
            self.set_setting("auto_interval", 0)
        self.set_setting("auto_custom_seconds", "", reload_settings=True)
        self.settings_changed()
        BulletinHelper.show_info("Своё время сброшено")

    def show_unit_dialog(self, activity, number):
        """Второе окно «Своего времени»: выбор единиц введённого числа."""
        def pick(builder, which):
            if not self.active or self._interval_dialog is not builder:
                return
            index = int(which)
            if not 0 <= index < len(intervals):
                return
            seconds = intervals[index]
            if seconds is None:
                BulletinHelper.show_error("Диапазон: от " + self.format_seconds(MIN_CUSTOM_SECONDS)
                                          + " секунды до 30 дней")
                return
            try:
                self.set_setting("auto_custom_seconds", self.format_seconds(seconds))
                self.set_setting("auto_interval", CUSTOM_INTERVAL_INDEX, reload_settings=True)
                self.settings_changed()
                BulletinHelper.show_success("Авто-отправка: " + self.interval_phrase(seconds))
            except Exception:
                self.logger.exception("Не удалось сохранить своё время")
                BulletinHelper.show_error("Не удалось сохранить интервал")
            builder.dismiss()

        try:
            intervals = []
            items = []
            for label, factor in CUSTOM_UNITS:
                seconds = number * factor
                if MIN_CUSTOM_SECONDS <= seconds <= CUSTOM_MAX_SECONDS:
                    seconds = round(seconds * 1000) / 1000
                    preview = self.interval_phrase(seconds).replace(".", ",")
                else:
                    seconds = None
                    preview = "вне диапазона"
                intervals.append(seconds)
                items.append(f"{label} — {preview}")

            dialog = AlertDialogBuilder(activity)
            dialog.set_title("«" + self.format_seconds(number).replace(".", ",") + "» — это:")
            dialog.set_items(items, pick)
            dialog.set_negative_button("Отмена", lambda builder, which: builder.dismiss())
            self._show_interval_dialog(dialog)
        except Exception as error:
            self.logger.exception(f"Своё время {__version__}: не удалось открыть выбор единиц")
            BulletinHelper.show_error(f"Выбор единиц ({__version__}): " + self._error_text(error))
            return False
        return True

    def cancel_auto(self, state):
        timer = state.get("auto_timer")
        if timer is not None:
            timer.cancel()
        state["auto_timer"] = None

    def restore(self, state, remove=False, keep_inline=False):
        try:
            if not keep_inline:
                self.cancel_motion(state)
                self.cancel_auto(state)
                state.pop("toggle_left", None)
            if state["button"].getVisibility() != View.GONE:
                state["button"].setVisibility(View.GONE)
            if not keep_inline and state["toggle"].getVisibility() != View.GONE:
                state["toggle"].setVisibility(View.GONE)
            if state.get("inline") and not keep_inline:
                edit = state["edit"]
                params = edit.getLayoutParams()
                if int(params.rightMargin) == state["reserved_margin"]:
                    params.rightMargin = state["native_margin"]
                    edit.setLayoutParams(params)
                state["inline"] = False
            if not keep_inline:
                self.restore_menu(state)
            if state["hidden"]:
                edit = state["edit"]
                edit.setFocusable(state["focusable"])
                edit.setFocusableInTouchMode(state["touch_focusable"])
                state["panel"].setAlpha(state["panel_alpha"])
                state["panel"].setVisibility(state["panel_visibility"])
                state["panel"].setImportantForAccessibility(state["panel_accessibility"])
                state["hidden"] = False
            if remove:
                self._set_position_tracking(state, False)
                for control in (state["button"], state["toggle"]):
                    parent = control.getParent()
                    if parent is not None:
                        parent.removeView(control)
                    control.setOnClickListener(None)
                    control.setOnLongClickListener(None)
        except Exception:
            self.logger.exception("Не удалось восстановить поле ввода")

    def remove_view(self, owner):
        state = self.states.pop(int(System.identityHashCode(owner)), None)
        if state:
            self.restore(state, remove=True)
