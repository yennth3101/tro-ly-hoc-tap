"""Hệ thống Trợ lý Học tập — điểm khởi chạy.

    python app.py run              chạy máy chủ (Waitress, cổng 8000)
    python app.py dev              chạy chế độ phát triển
    python app.py init             tạo cơ sở dữ liệu
    python app.py create-teacher   tạo tài khoản giảng viên
"""
import getpass
import os
import sqlite3
import sys

from werkzeug.security import generate_password_hash

import ai
import views_student  # noqa: F401  (registers routes)
import views_teacher  # noqa: F401
import views_home  # noqa: F401
import views_admin  # noqa: F401
from core import app
from db import init_db, now


def bootstrap_teacher(db_path):
    """On a cloud host without a shell: create the first teacher from ADMIN_USERNAME / ADMIN_PASSWORD."""
    user, pw = os.environ.get("ADMIN_USERNAME", "").strip().lower(), os.environ.get("ADMIN_PASSWORD", "")
    if not user or len(pw) < 6:
        return
    con = sqlite3.connect(db_path)
    if not con.execute("SELECT 1 FROM users WHERE username = ?", (user,)).fetchone():
        con.execute("INSERT INTO users (username, full_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
                    (user, os.environ.get("ADMIN_NAME", "Giảng viên"), generate_password_hash(pw), "teacher", now()))
        con.commit()
        print("Đã tạo tài khoản giảng viên", user)
    con.close()


def cli():
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a code page without Vietnamese
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    db_path = app.config["DATABASE"]
    if cmd == "init":
        init_db(db_path)
        print("Đã tạo cơ sở dữ liệu:", db_path)
    elif cmd == "create-teacher":
        init_db(db_path)
        username = input("Tên đăng nhập giảng viên (không dấu): ").strip().lower()
        full_name = input("Họ tên: ").strip()
        pw = getpass.getpass("Mật khẩu (ít nhất 6 ký tự): ")
        if len(pw) < 6 or not username:
            sys.exit("Tên đăng nhập trống hoặc mật khẩu quá ngắn.")
        con = sqlite3.connect(db_path)
        try:
            con.execute("INSERT INTO users (username, full_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
                        (username, full_name, generate_password_hash(pw), "teacher", now()))
            con.commit()
            print("Đã tạo tài khoản giảng viên", username)
        except sqlite3.IntegrityError:
            sys.exit("Tên đăng nhập đã tồn tại.")
    elif cmd in ("run", "dev"):
        init_db(db_path)
        bootstrap_teacher(db_path)
        port = int(os.environ.get("PORT", 8000))
        import socket
        with socket.socket() as probe:  # Windows lets a second server share the port silently; refuse instead
            probe.settimeout(1)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                print(f"Cổng {port} đang có một máy chủ khác chạy (có thể là cửa sổ chay.bat / chia-se-link.bat cũ).")
                print("Hãy đóng cửa sổ đó rồi chạy lại.")
                sys.exit(1)
        print("AI:", "đã bật" if ai.available() else "CHƯA bật — thêm ANTHROPIC_API_KEY vào tệp .env")
        if cmd == "dev":
            app.run(host="127.0.0.1", port=port, debug=True, threaded=True)
            return
        host = os.environ.get("HOST", "0.0.0.0")
        if sys.platform == "win32":
            # Keep Windows from idling into sleep / modern standby while the server window is open,
            # otherwise students reaching the public link get "A timeout occurred". Released when the server stops.
            import ctypes
            # On "Modern Standby" laptops an idle screen-off puts the machine into standby, so the display must
            # also be kept from idling off (closing the lid with lid action "Do nothing" still turns the panel off).
            ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED, ES_AWAYMODE_REQUIRED = 0x80000000, 0x1, 0x2, 0x40
            if ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED | ES_AWAYMODE_REQUIRED):
                print("Đã yêu cầu Windows giữ máy thức (không ngủ, không tự tắt màn hình) khi máy chủ đang chạy.")
        print(f"Hệ thống Trợ lý Học tập đang chạy tại http://localhost:{port}  (Ctrl+C để dừng)")
        try:
            from waitress import serve
            serve(app, host=host, port=port, threads=16, send_bytes=1, channel_timeout=600)
        except ImportError:
            app.run(host=host, port=port, threaded=True)
    else:
        print(__doc__)


if __name__ == "__main__":
    cli()
