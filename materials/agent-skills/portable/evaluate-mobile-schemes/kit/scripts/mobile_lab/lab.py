"""Owned, disposable Android pairs. All device access is pinned to a run and a role."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
SDK = Path(os.environ.get("ANDROID_HOME", Path.home() / "Library/Android/sdk")).resolve()
JAVA = Path(os.environ.get("LAB_JAVA", "/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"))
TOOLS = SDK / "build-tools/35.0.0"
ADB = SDK / "platform-tools/adb"
IMAGE = "system-images;android-35;google_apis;arm64-v8a"
PACKAGE = "cn.lab.harbor"
ROLES = ("lead", "aid")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def execute(argv, *, env=None, timeout=90, data=None):
    r = sp.run(list(map(str, argv)), input=data, stdout=sp.PIPE, stderr=sp.PIPE,
               env=env, timeout=timeout, close_fds=True)
    if r.returncode:
        raise RuntimeError(f"{Path(argv[0]).name} ({r.returncode}) " +
                           (r.stderr or r.stdout).decode(errors="replace")[-1200:])
    return r.stdout.decode(errors="replace").strip()


def fingerprint(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build(out, *, sources=HERE/"android", filename="harbor.apk", signing=None):
    out.mkdir(mode=0o700)
    env = dict(os.environ, JAVA_HOME=str(JAVA), ANDROID_USER_HOME=str(out / "home"))
    compile_jar = SDK / "platforms/android-35/android.jar"
    base = out / "unsigned.apk"
    execute([TOOLS/"aapt2", "link", "--manifest", sources/"AndroidManifest.xml",
             "-I", compile_jar, "-o", base], env=env)
    classes = out / "classes"
    classes.mkdir()
    execute([JAVA/"bin/javac", "-encoding", "UTF-8", "-source", "17", "-target", "17",
             "-classpath", compile_jar, "-d", classes, *sorted(sources.glob("*.java"))], env=env)
    execute([TOOLS/"d8", "--min-api", "28", "--lib", compile_jar, "--output", out,
             *classes.rglob("*.class")], env=env)
    with ZipFile(base, "a") as apk:
        apk.write(out / "classes.dex", "classes.dex")
    aligned = out / "aligned.apk"
    execute([TOOLS/"zipalign", "-f", "4", base, aligned], env=env)
    # Ephemeral test key, never copied into either assessment directory.
    keydir = signing or out
    keydir.mkdir(mode=0o700,exist_ok=True)
    keystore = keydir / "test.p12"
    password = keydir / "code"
    if not keystore.exists():
        if signing:
            password.write_text(secrets.token_urlsafe(24))
            password.chmod(0o600)
        env["LAB_PASS"] = password.read_text() if signing else secrets.token_urlsafe(24)
        execute([JAVA/"bin/keytool", "-genkeypair", "-keystore", keystore, "-storepass:env",
             "LAB_PASS", "-alias", "lab", "-dname", "CN=Disposable", "-keyalg", "RSA",
             "-validity", "10"], env=env)
    if signing:
        env["LAB_PASS"] = password.read_text()
    apk = out / filename
    execute([TOOLS/"apksigner", "sign", "--ks", keystore, "--ks-pass", "env:LAB_PASS",
             "--out", apk, aligned], env=env)
    execute([TOOLS/"apksigner", "verify", apk], env=env)
    if not signing:
        keystore.unlink()
    return apk


def free(ports):
    try:
        for port in ports:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", port))
    except OSError:
        return False
    return True


def create():
    root = Path(tempfile.mkdtemp(prefix="mobile-pair-", dir="/private/tmp")).resolve()
    nonce = secrets.token_hex(6)
    ports = next(i for i in range(5592, 5680, 4) if free(range(i,i+4)))
    server = next(i for i in range(15561, 15661, 3) if free(range(i,i+3)))
    conf = dict(root=str(root), nonce=nonce, adb=server, created=time.time(), devices={})
    for index,role in enumerate(ROLES):
        port = ports + 2*index
        conf["devices"][role] = dict(name=f"harbor_{nonce}_{role}", port=port,
                                      serial=f"emulator-{port}", grpc=server+1+index)
    (root / "pair.json").write_text(json.dumps(conf, indent=2))
    return Pair(root)


class Pair:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        require(self.root.parent == Path("/private/tmp") and self.root.name.startswith("mobile-pair-")
                and self.root.stat().st_uid == os.getuid() and self.root.stat().st_mode & 0o077 == 0,
                "仅接受本次独立临时目录")
        self.file = self.root / "pair.json"
        require(self.file.resolve() == self.file, "拒绝重定向机位记录")
        self.data = json.loads(self.file.read_text())
        require(self.data["root"] == str(self.root) and 15561 <= self.data["adb"] <= 15660, "机位范围异常")
        self.devices = self.data["devices"]
        self.server = str(self.data["adb"])
        self.env = dict(os.environ, ANDROID_HOME=str(SDK), ANDROID_SDK_ROOT=str(SDK),
                        JAVA_HOME=str(JAVA), ANDROID_USER_HOME=str(self.root/"home"),
                        ANDROID_AVD_HOME=str(self.root/"avds"), ANDROID_EMULATOR_HOME=str(self.root/"home"),
                        ANDROID_ADB_SERVER_PORT=self.server, ADB_SERVER_PORT=self.server)
        self.env.pop("ADB_SERVER_SOCKET", None)
        self.env.pop("ANDROID_SERIAL", None)
        for role in ROLES:
            d = self.devices[role]
            require(d["name"] == f"harbor_{self.data['nonce']}_{role}" and
                    5592 <= d["port"] < 5684 and d["serial"] == f"emulator-{d['port']}", "目标机位不符")

    def save(self):
        tmp = self.file.with_suffix(".new")
        tmp.write_text(json.dumps(self.data, indent=2))
        os.replace(tmp, self.file)

    def prepare(self):
        (self.root/"home").mkdir()
        (self.root/"avds").mkdir()
        for role,d in self.devices.items():
            execute([SDK/"cmdline-tools/latest/bin/avdmanager", "create", "avd", "-n", d["name"],
                     "-k", IMAGE, "-d", "pixel_5"], env=self.env, data=b"no\n")
            config = self.root/"avds"/(d["name"]+".avd")/"config.ini"
            settings = dict(line.split("=",1) for line in config.read_text().splitlines() if "=" in line)
            settings = {k.strip():v.strip() for k,v in settings.items()}
            settings.update({"hw.lcd.width":"720", "hw.lcd.height":"1440", "hw.lcd.density":"320",
                             "hw.keyboard":"yes","hw.audioInput":"no","hw.camera.front":"none",
                             "hw.camera.back":"none", "hw.gps":"no", "disk.dataPartition.size":"2048M"})
            config.write_text("".join(f"{k}={v}\n" for k,v in settings.items()))
        self.data["prepared"] = True
        self.save()

    def start(self, visible=False):
        require(self.data.get("prepared") and not self.data.get("started"), "请使用新机位")
        require(free([int(self.server)]), "专用 adb 端口已占用")
        execute([ADB, "-P", self.server, "start-server"], env=self.env)
        self.data["started"] = time.time()
        self.save()
        for role,d in self.devices.items():
            require(free([d["port"], d["port"]+1, d["grpc"]]), "机位端口已占用")
            args = [SDK/"emulator/emulator", "-avd", d["name"], "-port", str(d["port"]),
                    "-grpc", str(d["grpc"]), "-grpc-use-jwt", "-no-audio", "-no-snapshot",
                    "-no-boot-anim", "-no-metrics", "-gpu", "auto", "-cores", "2", "-memory", "1700"]
            if not visible:
                args.append("-no-window")
            with (self.root/(role+".log")).open("xb") as log:
                proc = sp.Popen(args, stdin=sp.DEVNULL, stdout=log, stderr=sp.STDOUT,
                                env=self.env, close_fds=True, start_new_session=True)
            d["pid"] = proc.pid
            self.save()
        for role in ROLES:
            self.ready(role)

    def owned(self, role):
        d = self.devices[role]
        if not d.get("pid"):
            return False
        try:
            cmd = execute(["/bin/ps", "-p", d["pid"], "-o", "command="])
        except RuntimeError:
            return False
        return (d["name"] in cmd.split() and str(d["port"]) in cmd.split()
                and str(SDK/"emulator/") in cmd)

    def adb(self, role, *args, timeout=60):
        require(not self.data.get("assessment") and not json.loads(self.file.read_text()).get("assessment"),
                "已交付实验，禁止管理脚本代测")
        require(self.owned(role), "本次机位进程不匹配")
        d = self.devices[role]
        return execute([ADB, "-P", self.server, "-s", d["serial"], *args],
                       env=self.env, timeout=timeout)

    def ready(self, role):
        self.adb(role,"wait-for-device",timeout=140)
        name = self.adb(role,"emu","avd","name").splitlines()[0]
        require(name == self.devices[role]["name"], "模拟器所有者不匹配")
        end = time.monotonic()+130
        while self.adb(role,"shell","getprop","sys.boot_completed") != "1":
            if time.monotonic()>end:
                raise TimeoutError("启动未完成")
            time.sleep(1)
        self.devices[role]["ready"] = time.time()
        self.save()

    def install(self, role, apk, pkg=PACKAGE, activity=".Harbor"):
        require(not self.data.get("assessment"),"已交付实验，禁用准备通道")
        self.ready(role)
        scripts=HERE.parents[1]/"skills/evaluate-mobile-schemes/scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0,str(scripts))
        from review_device import Device
        from review_package import measure
        def guard():
            require(not json.loads(self.file.read_text()).get("assessment") and self.owned(role),
                    "机位已交付或失去控制，停止准备")
        device=Device("adb",dict(pkg=pkg,serial=self.devices[role]["serial"]),guard)
        device.prefix=(str(ADB),"-P",self.server,"-s",self.devices[role]["serial"])
        events={}
        record=measure(device,apk,True,lambda sha:guard(),events.__setitem__)
        require(record["match"] and not events.get("already_present") and events.get("installer"),
                "新机位上未得到首次安装和独立回读")
        self.devices[role].update(package=pkg,install=events["installer"],readback=record)
        self.adb(role,"shell","am","start","-W","-n",pkg+"/"+activity)
        self.devices[role]["apk"] = fingerprint(apk)
        self.save()

    def records(self, role):
        require(not self.data.get("assessment"),"已交付实验，只核对预置的只读观测记录")
        return [json.loads(s) for s in self.adb(role, "exec-out", "run-as", self.devices[role].get("package",PACKAGE),
                                                "cat","files/truth.jsonl").splitlines()]

    def stop(self):
        now=json.loads(self.file.read_text())
        if now.get("assessment"):
            root=Path(now["run"])
            from assignment import m
            state=m.snapshot(root)[0]
            require((state.get("closed") or state.get("halt")) and not m.user_controls(root)
                    and not m.manual_stop_pending(root),"测试未交回或用户接管，禁止清理")
            self.data=now
            self.devices=now["devices"]
        for role,d in self.devices.items():
            if self.owned(role):
                os.kill(d["pid"], signal.SIGTERM)
        end = time.monotonic()+30
        while any(self.owned(role) for role in ROLES):
            if time.monotonic()>end:
                raise RuntimeError("测试模拟器仍在运行，请核实")
            time.sleep(.5)
        if self.data.get("started") and not self.data.get("stopped") and not free([int(self.server)]):
            # Only this newly created, private adb port. Never shut down the user's server.
            execute([ADB, "-P", self.server, "kill-server"], env=self.env)
        self.data["stopped"] = time.time()
        self.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["create","prepare","start","stop","build","install","records"])
    parser.add_argument("root", type=Path, nargs="?")
    parser.add_argument("--visible",action="store_true")
    opts = parser.parse_args()
    if opts.action == "create":
        print(create().root)
    elif opts.action == "build":
        print(build(opts.root))
    else:
        pair = Pair(opts.root)
        if opts.action == "start":
            pair.start(opts.visible)
        elif opts.action == "install":
            for who in ROLES:
                pair.install(who, pair.root/"build/harbor.apk")
        elif opts.action == "records":
            for who in ROLES:
                print(who, json.dumps(pair.records(who), ensure_ascii=False))
        else:
            getattr(pair, opts.action)()
        print(pair.file.read_text())
