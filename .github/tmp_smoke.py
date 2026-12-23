"""Temporary: install the wheel with the extra as a uv tool and run the command as a user would."""
import glob, json, os, pathlib, subprocess, sys, tempfile
wheel = pathlib.Path(glob.glob("dist-tmp/*.whl")[0]).resolve()
subprocess.run(["uv", "tool", "install", "--python", os.environ["PY"], f"difycult[graphon] @ {wheel.as_uri()}"], check=True)
bin_dir = subprocess.check_output(["uv", "tool", "dir", "--bin"], text=True).strip()
exe = os.path.join(bin_dir, "difycult")
root = pathlib.Path(tempfile.mkdtemp())
ok = True
def run(*a, want=0, **env):
    global ok
    r = subprocess.run([exe, *a], capture_output=True, env={**os.environ, **env})
    print("$", ascii(a[:3]), env, "->", r.returncode, "\n", ascii(r.stdout.decode("utf-8", "replace"))[-1500:], ascii(r.stderr.decode("utf-8", "replace"))[-1500:], flush=True)
    ok &= r.returncode == want
for mode in ("workflow", "chatflow"):
    d = root / f"{mode} \u6771\u4eac"
    run("create", str(d), "--mode", mode)
    run("e2e", "generate", "-C", str(d))
    run("e2e", "run", "--local", "-C", str(d))
    p = d / "e2e" / "testcases.json"
    s = json.loads(p.read_text(encoding="utf-8"))
    for c in s["cases"]:
        c["description"] = "\u6b63\u5e38\u7cfb"
    p.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    run("e2e", "run", "--local", "-C", str(d))
    run("e2e", "run", "--local", "-C", str(d), PYTHONIOENCODING="cp932")
    s["cases"][0]["expect_nodes"] = ["\u5b58\u5728\u3057\u306a\u3044"]
    p.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    run("e2e", "run", "--local", "-C", str(d), want=1)
    run("e2e", "analyze", "-C", str(d), want=1)
print("SMOKE", "OK" if ok else "FAILED")
sys.exit(not ok)
