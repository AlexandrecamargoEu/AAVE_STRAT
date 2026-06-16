"""Read-only focused check: Codee init + service active + dex/pools serving."""
import re
import sys
from pathlib import Path

import paramiko

HOST, USER = "199.247.3.163", "root"
CRED_FILE = r"F:\codefee\Volume_tracker\CLAUDE.md"
m = re.search(r"\*\*Password:\*\*\s*(\S+)", Path(CRED_FILE).read_text(encoding="utf-8"))
if not m:
    sys.exit("password not found")

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect(HOST, username=USER, password=m.group(1), timeout=20)


def run(cmd):
    _, out, err = cli.exec_command(cmd)
    return (out.read().decode() + err.read().decode()).strip()


print("is-active:", run("systemctl is-active bigdeposits"))
print("Codee init line:", run("journalctl -u bigdeposits --since '5 min ago' --no-pager | grep -F '[Codee]' | tail -3") or "(not found in window)")
print("dex/pools http:", run("journalctl -u bigdeposits --since '5 min ago' --no-pager | grep -F 'dex/pools' | tail -1") or "(none yet)")
print("ingest tick:", run("journalctl -u bigdeposits --since '10 min ago' --no-pager | grep -iE 'Ingestor|\\[GT\\]|crawl' | tail -3") or "(no tick since restart yet)")
cli.close()
