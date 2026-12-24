"""Offline, lossless JPEG sample muxer for short dedicated Hypium captures.
Preserve every original payload and host arrival time. Never fill gaps.
"""
import math
import struct

from mobile_review import need as require

SCALE=1_000_000

def intervals(seconds):
    require(len(seconds)>=2 and all(math.isfinite(t) for t in seconds),'缺投屏帧')
    pts=[round((x-seconds[0])*SCALE) for x in seconds]
    durations=[b-a for a,b in zip(pts,pts[1:])]
    require(all(d>0 for d in durations) and pts[-1]<2**32-1,'帧时钟异常')
    return durations+[1]

def pack(*numbers):
    return struct.pack('>'+str(len(numbers))+'I',*numbers)

def box(tag,*values):
    data=b''.join(values)
    return pack(len(data)+8)+tag.encode('ascii')+data

def full(tag,*values,flags=0):
    return box(tag,pack(flags),*values)

def size_of(jpeg):
    require(jpeg[:2]==b'\xff\xd8' and jpeg[-2:]==b'\xff\xd9','无效 JPEG')
    pos=2
    while pos+9<len(jpeg) and jpeg[pos]==255:
        length=int.from_bytes(jpeg[pos+2:pos+4],'big')
        require(length>=2,'无效 JPEG 段')
        if jpeg[pos+1] in (0xc0,0xc1,0xc2):
            h,w=struct.unpack_from('>HH',jpeg,pos+5)
            return w,h
        pos+=length+2
    raise ValueError("缺画面信息")

def build_movie(samples,durations):
    n=len(samples)
    require(n==len(durations) and n>=2,'帧表不符')
    w,h=size_of(samples[0])
    require((w,h)==(640,1380) and all(size_of(s)==(w,h) for s in samples),'实验画面尺寸变化')
    total=sum(durations)
    matrix=pack(65536,0,0,0,65536,0,0,0,0x40000000)
    head=box('ftyp',b'qt  ',pack(0),b'qt  ')
    offset=len(head)+8
    mvhd=full('mvhd',pack(0,0,SCALE,total,65536,0x1000000,0,0),matrix,bytes(24),pack(2))
    tkhd=full('tkhd',pack(0,0,1,0,total),bytes(16),matrix,pack(w<<16,h<<16),flags=7)
    mdhd=full('mdhd',pack(0,0,SCALE,total,0))
    hdlr=full('hdlr',b'mhlrvide',bytes(12),b'\x05Video')
    vmhd=full('vmhd',bytes(8),flags=1)
    dinf=box('dinf',full('dref',pack(1),full('url ',flags=1)))
    desc=box('jpeg',bytes(6),b'\x00\x01',bytes(16),struct.pack('>HHIIIH',w,h,72<<16,72<<16,0,1),
             b'\x04JPEG'+bytes(27),b'\x00\x18\xff\xff')
    stbl=box('stbl',full('stsd',pack(1),desc),full('stts',pack(n),*(pack(1,d) for d in durations)),
             full('stsc',pack(1,1,n,1)),full('stsz',pack(0,n),pack(*map(len,samples))),full('stco',pack(1,offset)))
    mdia=box('mdia',mdhd,hdlr,box('minf',vmhd,dinf,stbl))
    return head+box('mdat',*samples)+box('moov',mvhd,box('trak',tkhd,mdia))
