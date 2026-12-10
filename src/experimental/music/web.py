"""Now Playing settings for signed-in users."""

from __future__ import annotations

from io import BytesIO

from flask import jsonify, request, send_file

from common.board import board_width
from experimental.music.service import controller, sync_music
from experimental.music.settings import load_music_settings, save_music_settings


def _checked(flag: bool) -> str:
    return "checked" if flag else ""


def _selected(current: str, choice: str) -> str:
    return " selected" if current == choice else ""


def settings_card_html(settings=None) -> str:
    cfg = load_music_settings(settings)
    return f"""
        <div class="card" id="now_playing">
            <div class="card-title">Now Playing</div>
            <div class="phone-status" id="music_status_row" data-state="off">
                <span class="phone-dot" aria-hidden="true"></span>
                <div>
                    <div class="phone-name" id="music_name">Now Playing is off</div>
                    <div class="hint" id="music_detail">Shows the song from your iPhone. Music keeps playing through your headphones, speaker, or the phone.</div>
                </div>
            </div>
            <label class="dev-option">
                <input id="music_enabled" type="checkbox" {_checked(cfg.enabled)}>
                <div>
                    <div class="settings-row-title">Show the current song</div>
                    <div class="hint">Uses the same iPhone as notifications. GameLine does not become a speaker. The current lyric line comes from LRCLIB using the song title, artist, album, and length.</div>
                </div>
            </label>
            <div class="settings-row">
                <div class="settings-row-copy">
                    <div class="settings-row-title">When it appears</div>
                    <div class="hint">Scores return when the song pauses.</div>
                </div>
                <select id="music_behavior">
                    <option value="automatic"{_selected(cfg.behavior, "automatic")}>While a song is playing</option>
                    <option value="rotation"{_selected(cfg.behavior, "rotation")}>Rotate with scores</option>
                    <option value="standby"{_selected(cfg.behavior, "standby")}>Only when the board is idle</option>
                    <option value="alert"{_selected(cfg.behavior, "alert")}>Briefly when the song changes</option>
                    <option value="manual"{_selected(cfg.behavior, "manual")}>Only while this page asks</option>
                </select>
            </div>
            <label class="dev-option">
                <input id="music_artwork" type="checkbox" {_checked(cfg.artwork_enabled)}>
                <div>
                    <div class="settings-row-title">Album art</div>
                    <div class="hint">Sends the song title, artist, and album to MusicBrainz to find a cover. Cover images are copyrighted.</div>
                </div>
            </label>
            <label class="dev-option">
                <input id="music_karaoke" type="checkbox" {_checked(cfg.karaoke)}>
                <div>
                    <div class="settings-row-title">Karaoke</div>
                    <div class="hint">Shows the previous, current, and next lines. The current line fills in word by word only when it has word times. With this off, the current line shows beside the artist.</div>
                </div>
            </label>
            <label class="dev-option">
                <input id="music_colors" type="checkbox" {_checked(cfg.dynamic_colors)}>
                <div>
                    <div class="settings-row-title">Colors from the album</div>
                    <div class="hint">The progress bar picks up a color from the cover.</div>
                </div>
            </label>
            <img id="music_preview" class="music-preview" alt="Now Playing preview" width="{board_width(settings)}" height="32">
            <div id="music_note" class="hint"></div>
        </div>
        <script>
        (function () {{
            var root = document.getElementById("now_playing");
            if (!root) return;
            var note = document.getElementById("music_note");
            var enabled = document.getElementById("music_enabled");
            var artwork = document.getElementById("music_artwork");
            var behavior = document.getElementById("music_behavior");
            var colors = document.getElementById("music_colors");
            var karaoke = document.getElementById("music_karaoke");
            function post(path, body) {{
                return fetch(path, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify(body || {{}})
                }}).then(function (response) {{ return response.json(); }});
            }}
            function payload() {{
                return {{
                    enabled: enabled.checked,
                    behavior: behavior.value,
                    show_on_board: behavior.value === "manual",
                    artwork_enabled: artwork.checked,
                    karaoke: karaoke.checked,
                    dynamic_colors: colors.checked
                }};
            }}
            function say(text) {{
                note.textContent = text || "";
            }}
            function render(status) {{
                var settings = status.settings || {{}};
                enabled.checked = !!settings.enabled;
                artwork.checked = !!settings.artwork_enabled;
                karaoke.checked = !!settings.karaoke;
                colors.checked = settings.dynamic_colors !== false;
                behavior.value = settings.behavior || "automatic";
                var row = document.getElementById("music_status_row");
                var name = document.getElementById("music_name");
                var detail = document.getElementById("music_detail");
                var link = status.link || {{}};
                var title = status.title || "";
                var artist = status.artist || "";
                if (!settings.enabled) {{
                    row.setAttribute("data-state", "off");
                    name.textContent = "Now Playing is off";
                    detail.textContent = "Shows the song from your iPhone. Music keeps playing through your headphones, speaker, or the phone.";
                    return;
                }}
                if (status.simulated) {{
                    row.setAttribute("data-state", "idle");
                    name.textContent = "Simulated song";
                    detail.textContent = "This is a test, not your iPhone.";
                }} else if (title) {{
                    row.setAttribute("data-state", status.state === "playing" ? "on" : "idle");
                    name.textContent = title;
                    detail.textContent = artist || (status.state === "paused" ? "Paused" : "Playing");
                }} else if (link.connected && status.ams_update) {{
                    row.setAttribute("data-state", "on");
                    name.textContent = link.paired_name || "iPhone connected";
                    detail.textContent = "Waiting for a song.";
                }} else if (link.paired || link.connected) {{
                    row.setAttribute("data-state", "idle");
                    name.textContent = link.paired_name || "iPhone paired";
                    detail.textContent = "Connected for notifications. Waiting for Now Playing from the iPhone.";
                }} else {{
                    row.setAttribute("data-state", "idle");
                    name.textContent = "Looking for your iPhone";
                    detail.textContent = "On the iPhone, open Settings, then Bluetooth, and tap GameLine.";
                }}
                if (!document.hidden) {{
                    document.getElementById("music_preview").src = "/api/music/preview.png?t=" + Date.now();
                }}
            }}
            function refresh() {{
                if (document.hidden) return;
                fetch("/api/music/status").then(function (response) {{
                    return response.json();
                }}).then(function (body) {{
                    if (body && body.status) render(body.status);
                }}).catch(function () {{}});
            }}
            function save() {{
                return post("/api/music/settings", payload()).then(function (body) {{
                    if (body && body.status) render(body.status);
                    if (body && body.message) say(body.message);
                    return body;
                }}).catch(function () {{
                    say("Could not save Now Playing.");
                }});
            }}
            enabled.addEventListener("change", save);
            behavior.addEventListener("change", save);
            colors.addEventListener("change", save);
            karaoke.addEventListener("change", function () {{
                if (karaoke.checked) {{
                    var allowed = window.confirm(
                        "Karaoke shows the lines around the one being sung and highlights it in time with the song. Continue?"
                    );
                    if (!allowed) {{
                        karaoke.checked = false;
                        return;
                    }}
                }}
                save();
            }});
            artwork.addEventListener("change", function () {{
                if (artwork.checked) {{
                    var allowed = window.confirm(
                        "Album art sends the song title, artist, and album to MusicBrainz. Cover images are copyrighted. Continue?"
                    );
                    if (!allowed) {{
                        artwork.checked = false;
                        return;
                    }}
                }}
                save();
            }});
            refresh();
            window.setInterval(refresh, 2000);
        }})();
        </script>
    """


def register_routes(app, login_required, current_user, get_settings):
    del current_user, get_settings
    base = "/api/music"

    def _status():
        status = controller.status()
        try:
            from experimental.iphone_notifications.service import controller as link

            radio = link.status()
            status["link"] = {
                "adapter_present": radio.get("adapter_present"),
                "adapter_powered": radio.get("adapter_powered"),
                "bluez_available": radio.get("bluez_available"),
                "bluez_version": radio.get("bluez_version"),
                "paired": radio.get("paired"),
                "paired_name": radio.get("paired_name"),
                "connected": radio.get("connected"),
                "ancs_discovered": radio.get("ancs_discovered"),
                "reconnect_attempts": radio.get("reconnect_attempts"),
                "last_error": radio.get("last_error"),
                "summary": radio.get("summary"),
            }
        except Exception:
            status["link"] = {}
        return status

    @app.route(base + "/status", methods=["GET"])
    @login_required
    def music_status():
        return jsonify({"ok": True, "status": _status()})

    @app.route(base + "/settings", methods=["POST"])
    @login_required
    def music_settings():
        body = request.get_json(silent=True) or {}
        save_music_settings(body if isinstance(body, dict) else {})
        sync_music()
        status = _status()
        message = ""
        if status.get("enabled") and not (status.get("link") or {}).get("paired"):
            message = "On the iPhone, open Settings, then Bluetooth, and tap GameLine."
        elif status.get("enabled"):
            message = "If a song is already playing, it will show after the iPhone reconnects."
        return jsonify({"ok": True, "message": message, "status": status})

    @app.route(base + "/preview.png", methods=["GET"])
    @login_required
    def music_preview():
        return send_file(BytesIO(controller.preview_png()), mimetype="image/png", max_age=0)

    @app.route(base + "/cache/clear", methods=["POST"])
    @login_required
    def music_clear_cache():
        controller.clear_cache()
        return jsonify({"ok": True})
