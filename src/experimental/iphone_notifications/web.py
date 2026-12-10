"""iPhone notification settings for signed-in users."""

from __future__ import annotations

from html import escape

from flask import jsonify, request

from experimental.iphone_notifications.apps import PHONE_APPS
from experimental.iphone_notifications.service import controller, sync_iphone_notifications
from experimental.iphone_notifications.settings import load_iphone_settings, save_iphone_settings


def _checked(flag: bool) -> str:
    return "checked" if flag else ""


def _selected(current: str, choice: str) -> str:
    return " selected" if current == choice else ""


def _app_picker_html(selected: tuple[str, ...]) -> str:
    chosen = set(selected)
    parts = []
    for app in PHONE_APPS:
        checked = "checked" if app.key in chosen else ""
        parts.append(
            f'<label class="phone-app"><input type="checkbox" data-app="{escape(app.key)}" {checked}>'
            f"<span>{escape(app.label)}</span></label>"
        )
    return "".join(parts)


def settings_card_html(settings=None) -> str:
    """Settings card for connecting one iPhone."""

    cfg = load_iphone_settings(settings)
    apps_hidden = "" if not cfg.allow_all_apps else " hidden"
    return f"""
        <div class="card" id="iphone">
            <div class="card-title">iPhone</div>
            <div class="phone-status" id="phone_status" data-state="off">
                <span class="phone-dot" aria-hidden="true"></span>
                <div>
                    <div class="phone-name" id="phone_name">iPhone notifications are off</div>
                    <div class="hint" id="phone_detail">Turn them on to show alerts from your iPhone.</div>
                </div>
            </div>
            <label class="dev-option">
                <input id="phone_enabled" type="checkbox" {_checked(cfg.enabled)}>
                <div>
                    <div class="settings-row-title">Show iPhone notifications</div>
                    <div class="hint">Texts, calls, and other alerts appear on the board, then the scores come back.</div>
                </div>
            </label>
            <div class="settings-row">
                <div class="settings-row-copy">
                    <div class="settings-row-title">What appears</div>
                    <div class="hint">Private shows the app only. Standard adds the title. Detailed also shows the message, which anyone near the board can read.</div>
                </div>
                <select id="phone_privacy">
                    <option value="private"{_selected(cfg.privacy, "private")}>Private</option>
                    <option value="standard"{_selected(cfg.privacy, "standard")}>Standard</option>
                    <option value="detailed"{_selected(cfg.privacy, "detailed")}>Detailed</option>
                </select>
            </div>
            <div class="settings-row">
                <div class="settings-row-copy">
                    <div class="settings-row-title">Time on the board</div>
                    <div class="hint">How long each notification stays up.</div>
                </div>
                <input id="phone_duration" type="number" min="2" max="30" value="{int(cfg.duration_seconds)}">
            </div>
            <label class="dev-option">
                <input id="phone_allow_all" type="checkbox" {_checked(cfg.allow_all_apps)}>
                <div>
                    <div class="settings-row-title">Allow all notifications</div>
                    <div class="hint">Turn this off to choose Messages, Instagram, X, ESPN, and the other apps below. Apps that are not listed stay off.</div>
                </div>
            </label>
            <div class="phone-apps" id="phone_apps"{apps_hidden}>
                {_app_picker_html(cfg.allowed_apps)}
            </div>
            <ol class="phone-steps" id="phone_steps">
                <li>The first time, open Settings, then Bluetooth, and tap GameLine.</li>
                <li>Accept the prompt that asks to allow notifications. After that, the iPhone reconnects on its own when the board turns on.</li>
                <li>Forget this iPhone only if that prompt never appears. Then tap GameLine again.</li>
            </ol>
            <div class="phone-actions">
                <button type="button" class="primary-button" id="phone_connect">Connect iPhone</button>
                <button type="button" class="secondary-button" id="phone_cancel" hidden>Cancel</button>
                <button type="button" class="secondary-button" id="phone_forget" hidden>Forget this iPhone</button>
            </div>
            <div id="phone_note" class="hint"></div>
        </div>
        <script>
        (function () {{
            var root = document.getElementById("iphone");
            if (!root) return;
            var note = document.getElementById("phone_note");
            var privacy = document.getElementById("phone_privacy");
            var duration = document.getElementById("phone_duration");
            var enabled = document.getElementById("phone_enabled");
            var allowAll = document.getElementById("phone_allow_all");
            var appList = document.getElementById("phone_apps");
            var savingApps = 0;
            var previousPrivacy = privacy.value;
            function selectedApps() {{
                var keys = [];
                appList.querySelectorAll("input[data-app]").forEach(function (box) {{
                    if (box.checked) keys.push(box.getAttribute("data-app"));
                }});
                return keys;
            }}
            function say(text) {{
                note.textContent = text || "";
            }}
            function post(path, body) {{
                return fetch(path, {{
                    method: "POST",
                    credentials: "same-origin",
                    headers: {{"Content-Type": "application/json", "Accept": "application/json"}},
                    body: JSON.stringify(body || {{}})
                }}).then(function (response) {{
                    return response.json().catch(function () {{ return {{}}; }}).then(function (payload) {{
                        payload = payload || {{}};
                        if (!response.ok || payload.ok === false) {{
                            say(payload.message || "That did not work. Try again.");
                        }} else {{
                            say(payload.message || "");
                        }}
                        if (payload.status) render(payload.status);
                        return payload;
                    }});
                }}).catch(function () {{
                    say("The board did not answer.");
                }});
            }}
            function save(extra) {{
                savingApps += 1;
                var body = {{
                    enabled: enabled.checked,
                    display_on_led: true,
                    privacy: privacy.value,
                    duration_seconds: duration.value,
                    allow_all_apps: allowAll.checked,
                    allowed_apps: selectedApps()
                }};
                if (extra) {{
                    Object.keys(extra).forEach(function (key) {{ body[key] = extra[key]; }});
                }}
                appList.hidden = allowAll.checked;
                return post("/api/iphone-notifications/settings", body).then(function (payload) {{
                    savingApps = Math.max(0, savingApps - 1);
                    return payload;
                }}, function (error) {{
                    savingApps = Math.max(0, savingApps - 1);
                    throw error;
                }});
            }}
            function view(status) {{
                var name = status.paired_name || "iPhone";
                if (!status.enabled) {{
                    return {{
                        state: "off",
                        title: "iPhone notifications are off",
                        detail: "Turn them on to show alerts from your iPhone."
                    }};
                }}
                if (!status.bluez_available || !status.adapter_present || !status.adapter_powered) {{
                    return {{
                        state: "unavailable",
                        title: "Bluetooth is unavailable",
                        detail: status.last_error || "The display radio is not ready."
                    }};
                }}
                if (status.pairing) {{
                    return {{
                        state: "pairing",
                        title: "Looking for your iPhone",
                        detail: "Open Bluetooth settings, tap GameLine, and accept the notification prompt. " + status.pairing_seconds_left + " seconds left."
                    }};
                }}
                if (status.ancs_ready) {{
                    return {{
                        state: "connected",
                        title: name,
                        detail: "Connected. New notifications show on the board."
                    }};
                }}
                if (status.paired && (status.connected || status.reconnect_phase === "reconnecting")) {{
                    return {{
                        state: "reconnecting",
                        title: name,
                        detail: "Reconnecting. The iPhone joins again on its own after a restart."
                    }};
                }}
                if (status.paired) {{
                    return {{
                        state: "waiting",
                        title: name,
                        detail: "Paired. The iPhone reconnects on its own when the board turns on."
                    }};
                }}
                return {{
                    state: "ready",
                    title: "No iPhone connected",
                    detail: "Connect the iPhone that should send notifications here."
                }};
            }}
            function render(status) {{
                if (!status) return;
                if (document.activeElement !== privacy) privacy.value = status.privacy || "private";
                if (document.activeElement !== duration) duration.value = status.duration_seconds || 5;
                if (document.activeElement !== enabled) enabled.checked = !!status.enabled;
                if (!savingApps && document.activeElement !== allowAll) {{
                    allowAll.checked = status.allow_all_apps !== false;
                }}
                if (!savingApps && !appList.contains(document.activeElement)) {{
                    var allowed = status.allowed_apps || [];
                    appList.querySelectorAll("input[data-app]").forEach(function (box) {{
                        box.checked = allowed.indexOf(box.getAttribute("data-app")) !== -1;
                    }});
                }}
                appList.hidden = allowAll.checked;
                previousPrivacy = privacy.value;
                var shown = view(status);
                document.getElementById("phone_status").setAttribute("data-state", shown.state);
                document.getElementById("phone_name").textContent = shown.title;
                document.getElementById("phone_detail").textContent = shown.detail;
                var steps = document.getElementById("phone_steps");
                var connect = document.getElementById("phone_connect");
                var cancel = document.getElementById("phone_cancel");
                var forget = document.getElementById("phone_forget");
                var needsSetup = shown.state === "ready" || shown.state === "pairing" || shown.state === "off";
                steps.hidden = !needsSetup;
                connect.hidden = shown.state === "pairing" || status.paired;
                cancel.hidden = shown.state !== "pairing";
                forget.hidden = !status.paired;
                if (shown.state === "connected") say("");
                else if (status.last_error) say(status.last_error);
            }}
            function refresh() {{
                fetch("/api/iphone-notifications/status", {{
                    credentials: "same-origin",
                    headers: {{"Accept": "application/json"}}
                }}).then(function (response) {{
                    return response.json();
                }}).then(function (payload) {{
                    if (payload && payload.status) render(payload.status);
                }}).catch(function () {{}});
            }}
            enabled.addEventListener("change", function () {{ save(); }});
            duration.addEventListener("change", save);
            allowAll.addEventListener("change", function () {{ save(); }});
            appList.querySelectorAll("input[data-app]").forEach(function (box) {{
                box.addEventListener("change", function () {{ save(); }});
            }});
            privacy.addEventListener("change", function () {{
                if (privacy.value === "detailed") {{
                    var allowed = window.confirm(
                        "Detailed mode shows message text on the board. Anyone who can see the board can read it. Continue?"
                    );
                    if (!allowed) {{
                        privacy.value = previousPrivacy;
                        return;
                    }}
                }}
                previousPrivacy = privacy.value;
                save();
            }});
            document.getElementById("phone_connect").addEventListener("click", function () {{
                enabled.checked = true;
                save({{enabled: true, display_on_led: true}}).then(function (payload) {{
                    if (payload && payload.ok !== false) {{
                        return post("/api/iphone-notifications/pairing/start");
                    }}
                }});
            }});
            document.getElementById("phone_cancel").addEventListener("click", function () {{
                post("/api/iphone-notifications/pairing/stop");
            }});
            document.getElementById("phone_forget").addEventListener("click", function () {{
                if (!window.confirm("Forget this iPhone? You can connect it again later.")) return;
                post("/api/iphone-notifications/forget");
            }});
            refresh();
            window.setInterval(refresh, 2000);
        }})();
        </script>
    """


def developer_section_html(settings=None) -> str:
    """Kept so older callers still receive the customer card."""

    return settings_card_html(settings)


def register_routes(app, login_required, current_user, get_settings):
    base = "/api/iphone-notifications"

    @app.route(base + "/status", methods=["GET"])
    @login_required
    def iphone_notification_status():
        return jsonify({"ok": True, "status": controller.status()})

    @app.route(base + "/settings", methods=["POST"])
    @login_required
    def iphone_notification_settings():
        body = request.get_json(silent=True) or {}
        cfg = save_iphone_settings(body if isinstance(body, dict) else {})
        sync_iphone_notifications()
        return jsonify({
            "ok": True,
            "message": "Saved.",
            "status": controller.status(),
            "privacy": cfg.privacy,
            "enabled": cfg.enabled,
        })

    def _command(action):
        message = action()
        if message:
            return jsonify({
                "ok": False,
                "message": message,
                "status": controller.status(),
            }), 409
        return jsonify({"ok": True, "status": controller.status()})

    @app.route(base + "/pairing/start", methods=["POST"])
    @login_required
    def iphone_notification_pair():
        return _command(controller.start_pairing)

    @app.route(base + "/pairing/stop", methods=["POST"])
    @login_required
    def iphone_notification_pair_stop():
        return _command(controller.stop_pairing)

    @app.route(base + "/disconnect", methods=["POST"])
    @login_required
    def iphone_notification_disconnect():
        return _command(controller.disconnect_phone)

    @app.route(base + "/forget", methods=["POST"])
    @login_required
    def iphone_notification_forget():
        return _command(controller.forget_phone)

    @app.route(base + "/reconnect", methods=["POST"])
    @login_required
    def iphone_notification_reconnect():
        return _command(controller.reconnect_phone)

    @app.route(base + "/simulate", methods=["POST"])
    @login_required
    def iphone_notification_simulate():
        body = request.get_json(silent=True) or {}
        message = controller.simulate(str(body.get("kind") or "message"))
        if message:
            return jsonify({
                "ok": False,
                "message": message,
                "status": controller.status(),
            }), 409
        return jsonify({
            "ok": True,
            "message": "Simulated notification queued.",
            "status": controller.status(),
        })

    @app.route(base + "/history/clear", methods=["POST"])
    @login_required
    def iphone_notification_clear():
        controller.clear_history()
        return jsonify({"ok": True, "status": controller.status()})
