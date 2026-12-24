"""Explicit machine-wide consent for an isolated 6.1.1 emulator only."""
from pathlib import Path
from lab import require,fingerprint
from harmony_machine import machine,Device
from harmony_consent import enter,subject
from review_capture import emulator_pid
import review_harmony
from review_dedicated import AGENT,MODE,check_machine
from assignment import m

def authorize(folder,lane,guard,root,where,prepare,base,info):
    guard()
    record=machine(base)
    serial=lane['serial']
    require(record.get('dedicated') is True and record['serial']==serial and
            record['process']==info['emulator']==emulator_pid(serial),"机位与新建记录不符")
    dev=Device('hdc',lane,guard)
    check_machine(dev,record['process'])
    marker=base/'scope.json'
    binding=dict(root=str(where),scope=info['scope'],target=dev.pkg,serial=serial,emulator=record['process'])
    if marker.exists():
        require(m.read(marker)==binding,'专机已配给其他测评')
    else:
        with marker.open('x') as f:
            import json
            json.dump(binding,f)
    private=folder/(where.name+'-'+serial.split(':')[-1])
    require(private.resolve()==private,'安装记录路径异常')
    private.mkdir(mode=0o700,exist_ok=True)
    proof=subject(private,dev,lane,prepare,root)
    if prepare and not dev.shell('pidof',dev.pkg).strip():enter(dev,proof)
    identity=review_harmony.foreground(dev)
    asset=Path.home()/'Library/Caches/evaluate-mobile-schemes'/('uitest-'+AGENT+'.so')
    require(asset.resolve()==asset and asset.is_file() and fingerprint(asset)==AGENT,'缺已核实的 ARM64 投屏组件')
    remote='/data/local/tmp/agent.so'
    if dev.shell('if [ -e /data/local/tmp/agent.so ]; then echo old; else echo new; fi').strip()==b'new':
        require(b'FileTransfer finish' in dev.run(*dev.prefix,'file','send',str(asset),remote,timeout=15),'未送达投屏组件')
    require(dev.shell('sha256sum',remote).decode().split()==[AGENT,remote],'设备组件不一致，拒绝覆盖')
    review_harmony.foreground(dev,identity)
    return dict(binding,**identity,subject=proof,mode=MODE,agent=AGENT,approved_device=True)
