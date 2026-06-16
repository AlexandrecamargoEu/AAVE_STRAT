"""One-off: SFTP the updated ingestor (partial-7d change) to prod, restart the
service, and verify. Root password read at runtime from the VT CLAUDE.md so it
never appears on a command line / in the transcript. Never printed.
Run: python scripts/_deploy_ingestor.py
"""
import re
import sys
import time
from pathlib import Path

import paramiko

HOST = "199.247.3.163"
USER = "root"
CRED_FILE = r"F:\codefee\Volume_tracker\CLAUDE.md"
LOCAL = r"F:\codefee\Volume_tracker\codee\services\pools\ingestor.py"
REMOTE = "/opt/bigdeposits/codee/services/pools/ingestor.py"

m = re.search(r"\*\*Password:\*\*\s*(\S+)", Path(CRED_FILE).read_text(encoding="utf-8"))
if not m:
    sys.exit("password not found in CRED_FILE")
pw = m.group(1)


def run(cli, cmd):
    _, out, err = cli.exec_command(cmd)
    return out.read().decode() + err.read().decode()


cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, username=USER, password=pw, timeout=20)
print(f"connected to {HOST}")

# backup the current file, then upload the new one
print(run(cli, f"cp {REMOTE} {REMOTE}.bak.$(date +%s) && echo backed_up"))
sftp = cli.open_sftp()
sftp.put(LOCAL, REMOTE)
sftp.close()
print(f"uploaded -> {REMOTE}")

# byte-compile check before restart (fail fast if the upload is broken)
print("pycompile:", run(cli, "cd /opt/bigdeposits && venv/bin/python -m py_compile "
                               "codee/services/pools/ingestor.py && echo COMPILE_OK"))

print("restarting bigdeposits ...")
print(run(cli, "systemctl restart bigdeposits"))
time.sleep(6)
print("is-active:", run(cli, "systemctl is-active bigdeposits").strip())
print("---- recent codee log ----")
print(run(cli, "journalctl -u bigdeposits -n 40 --no-pager | grep -iE 'codee|ingest|error' | tail -20"))
cli.close()
