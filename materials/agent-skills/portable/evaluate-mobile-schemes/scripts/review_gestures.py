"""Finite gestures on a freshly validated surface. No retries after DOWN."""
import json
import math
import re
import socket
import time
from mobile_review import need

def shape(start,end,via,second):
    """Reject crossed fingers and non-zoom translations before any event."""
    if second:
        left,right=second
        v=[b-a for a,b in zip(start,left)]
        w=[b-a for a,b in zip(end,right)]
        need(left!=right and start!=end and sum(a*b for a,b in zip(v,w))>0 and
             min(math.hypot(*v),math.hypot(*w))>=12 and abs(math.hypot(*v)-math.hypot(*w))>=8,
             "两指须有各自的轨迹和明确间距变化，不得交叉")
    else:
        pts=(start,*via,end)
        need(all(a!=b for a,b in zip(pts,pts[1:])),"连续拖动的相邻点不能重合")

def android_path(dev,points,ms):
    def emit(what,where):
        dev.focus()
        dev.shell("input","touchscreen","motionevent",what,*where)
    emit("DOWN",points[0])
    then=time.monotonic()
    count=0
    steps=max(2,min(6,round(ms/(85*(len(points)-1)))))
    for a,b in zip(points,points[1:]):
        for i in range(1,steps+1):
            count+=1
            due=then+ms*count/(1000*steps*(len(points)-1))
            while time.monotonic()<due:
                dev.guard()
                time.sleep(max(0,min(.04,due-time.monotonic())))
            emit("MOVE",[round(x+(y-x)*i/steps) for x,y in zip(a,b)])
    emit("UP",points[-1])
    return dict(moves=count,host_ms=round((time.monotonic()-then)*1000))

def harmony_path(dev,points,ms,check):
    """Use the pre-provisioned UI test service. No automatic restart or installation."""
    def port(*args):
        return dev.run(*dev.prefix,"fport",*args,timeout=6)
    dst="localabstract:uitest_socket"
    # Reuse only the transfer explicitly held by this device's active recording.
    current=getattr(dev,"capture_port",None)
    routes=[line.split() for line in port("ls").decode().splitlines()
            if line.split()[:1]==[dev.prefix[-1]] and dst in line.split()]
    if current is not None:
        need(type(current) is int and 1024<current<65536 and
             routes==[[dev.prefix[-1],"tcp:"+str(current),dst,"[Forward]"]],"本机录屏通道已变更")
        number=current
    else:
        need(not routes,"本机已有投屏或手势连接，禁止抢占")
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            number=s.getsockname()[1]
        src="tcp:"+str(number)
        need(b"result:OK" in port(src,dst),"本机手势服务未就绪")
    try:
        with socket.create_connection(("127.0.0.1",number),timeout=6) as sock,sock.makefile("rb") as f:
            def rpc(name,owner,*args):
                dev.guard()
                params=dict(api=name,this=owner,args=list(args),message_type="hypium")
                envelope=dict(module="com.ohos.devicetest.hypiumApiHelper",method="callHypiumApi",params=params,
                              request_id=str(time.time_ns()),call="xdevice",client="127.0.0.1")
                sock.sendall(json.dumps(envelope,separators=(",",":")).encode()+b"\n")
                reply=json.loads(f.readline(4096))
                need("result" in reply and not reply.get("error"),"轨迹服务响应无效，先核现场")
                return reply["result"]
            driver=rpc("Driver.create","Driver#0")
            # Keep the exact corners while exposing intermediate motion to the app.
            samples=[points[0]]
            for a,b in zip(points,points[1:]):
                n=min(6,max(1,round(math.dist(a,b)/90)))
                samples.extend(tuple(round(x+(y-x)*j/n) for x,y in zip(a,b)) for j in range(1,n+1))
            points=samples
            matrix=rpc("PointerMatrix.create","PointerMatrix#0",1,len(points))
            need(isinstance(driver,str) and re.fullmatch(r"Driver#\d+",driver) and
                 isinstance(matrix,str) and re.fullmatch(r"PointerMatrix#\d+",matrix),"轨迹初始化失败")
            for i,(x,y) in enumerate(points):
                need(rpc("PointerMatrix.setPoint",matrix,0,i,dict(x=x,y=y)) is None,"轨迹点未确认")
            speed=round(sum(math.dist(a,b) for a,b in zip(points,points[1:]))*1000/ms)
            need(200<=speed<=40000,"连续拖动需 200–40000 像素/秒，先调整 ms")
            check()
            need(rpc("Driver.injectMultiPointerAction",driver,matrix,speed) is True,
                 "整条手势未获确认，请查原件")
            return dict(speed=speed,samples=len(points))
    finally:
        if current is None:
            need(b"success" in port("rm",src,dst),"本机轨迹连接未确认释放")

def transmit(dev,action,start,end,argument,check):
    """Points originate in the host's bounds-checked request, never an arbitrary command."""
    need(all(isinstance(p,(tuple,list)) and len(p)==2 and
             all(type(v) is int and 0<v<=16384 for v in p) for p in (start,end)),"手势起落点无效")
    if action=="drag":
        travel,hold=argument if isinstance(argument,tuple) else (argument,650)
        need(not dev.adb and type(hold) is int and 500<=hold<=2500 and
             type(travel) is int and 500<=travel<=2500 and start!=end,"鸿蒙按住和移动各需 500–2500 毫秒")
        check()
        msg=dev.shell("uinput","-T","-g",*start,*end,hold,hold+travel,timeout=8).decode()
        need(f"pressTimems:{hold}" in msg.splitlines() and f"totalTimeMs:{hold+travel}" in msg.splitlines(),
             "鸿蒙未返回指定长按与移动参数，先看原件")
        return dict(hold_ms=hold,travel_ms=travel,backend="uinput")
    ms,extra=argument
    need(type(ms) is int and 100<=ms<=2500 and action in ("pinch","path"),"手势类型或时间无效")
    need(all(len(p)==2 and all(type(n) is int and 0<n<=16384 for n in p) for p in (start,end,*extra)),
         "轨迹点无效")
    if action=="path":
        need(1<=len(extra)<=6,"连续拖动需 1 到 6 个中间点")
        shape(start,end,extra,None)
        check()
        points=(start,*extra,end)
        return android_path(dev,points,ms) if dev.adb else harmony_path(dev,points,ms,check)
    need(len(extra)==2,"双指须明确第二指起落点")
    shape(start,end,None,extra)
    coords=(*start,*end,*extra[0],*extra[1])
    check()
    if dev.adb:
        need(re.fullmatch(r'[A-Za-z][\w]*(?:\.[A-Za-z][\w]*)+',dev.pkg,re.ASCII),"包名异常")
        msg=dev.shell("am","instrument","-w","-r","-e","subject",dev.pkg,"-e","points",
                      ",".join(map(str,coords)),"-e","ms",ms,"cn.mobilelab.touch/.Pinch",timeout=14)
        need(b"gesture=pinch_sent" in msg and b"INSTRUMENTATION_CODE: -1" in msg,
             "双指未确认，请核对专机助手和应用原件，勿重发")
    else:
        msg=dev.shell("uinput","-T","-m",*coords,ms,timeout=7).decode()
        need("fingerCount:2" in msg.splitlines() and "smoothTimeMs:"+str(ms) in msg.splitlines(),"双指未确认，先核现场")
    return dict(fingers=2)

def ready(dev,action):
    """The session owns the trusted helper digest. Scripts never choose the tool or package."""
    if dev.adb and action=='pinch':
        need(dev.shell('getprop','ro.build.version.sdk').strip()==b'35' and
             dev.shell('getprop','ro.kernel.qemu').strip()==b'1',"双指只在 Android 35 测试模拟器校准")
        expected=getattr(dev,'pinch_sha',None)
        need(isinstance(expected,str) and re.fullmatch('[a-f0-9]{64}',expected),"缺专机双指助手安装回执，未发令")
        path=dev.shell("pm","path","cn.mobilelab.touch").decode().strip()
        need(re.fullmatch(r"package:/data/app/[a-zA-Z0-9=_.~/+-]+/base\.apk",path,re.ASCII)
             and dev.shell('sha256sum',path[8:]).decode().split()[:1]==[expected],"本机双指助手与安装回执不符")
    if not dev.adb:
        need(dev.shell("param","get","const.ohos.apiversion").strip()==b'24' and
             dev.shell("param","get","const.product.model").strip()==b'emulator',"仅在鸿蒙 6.1.1 测试模拟器校准")
        if action=='path':
            need(dev.shell('sha256sum','/data/local/tmp/agent.so').decode().split()[:1]==[
              'e1b8e75fad983aa29640784ee4b457fe7ac1c916a15f72c8b899d5a7716da651'],"本机轨迹组件未确认")
