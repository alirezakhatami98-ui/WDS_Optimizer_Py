import json
import os
import subprocess
import sys


def test_adapter_process_handshake_and_shutdown():
    env = os.environ.copy()
    source_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = source_root + (os.pathsep + existing if existing else "")

    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "wds_optimizer.desktop_adapter"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        ready = json.loads(process.stdout.readline())
        assert ready["protocol_version"] == 1
        assert ready["type"] == "ready"

        request = {
            "protocol_version": 1,
            "request_id": "test-shutdown",
            "type": "shutdown",
            "payload": {},
        }
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()

        ack = json.loads(process.stdout.readline())
        assert ack["request_id"] == "test-shutdown"
        assert ack["type"] == "ack"
        assert ack["payload"]["shutting_down"] is True
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)



def test_adapter_exits_after_malformed_ipc_frame():
    env = os.environ.copy()
    source_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = source_root + (os.pathsep + existing if existing else "")

    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "wds_optimizer.desktop_adapter"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        ready = json.loads(process.stdout.readline())
        assert ready["type"] == "ready"

        process.stdin.write("{malformed json}\n")
        process.stdin.flush()

        fault = json.loads(process.stdout.readline())
        assert fault["type"] == "protocol_error"
        assert "Invalid JSON frame" in fault["payload"]["message"]
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)



def test_adapter_reports_unterminated_frame_at_eof():
    env = os.environ.copy()
    source_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = source_root + (os.pathsep + existing if existing else "")

    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "wds_optimizer.desktop_adapter"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        ready = json.loads(process.stdout.readline())
        assert ready["type"] == "ready"

        process.stdin.write('{"protocol_version":1,"request_id":"partial"')
        process.stdin.close()

        fault = json.loads(process.stdout.readline())
        assert fault["type"] == "protocol_error"
        assert "not newline-terminated" in fault["payload"]["message"]
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
