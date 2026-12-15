"""Bounded-memory current-source line reads, with unchanged-source proof."""
from . import recovery

class RangeSink:
    def __init__(self,start,end):
        self.start,self.end=start,end
        self.line=1
        self.parts=[]
        self.size=0
        self.last=b"";self.seen=False
    def write(self,chunk):
        self.last=chunk[-1:];self.seen=True
        for i,part in enumerate(chunk.split(b"\n")):
            if i:self.line+=1
            if self.start<=self.line<=self.end:
                piece=(b"\n" if i and self.line>self.start else b"")+part
                self.size+=len(piece)
                if self.size>2_000_000:raise ValueError("SOURCE_RANGE_SIZE_LIMIT")
                self.parts.append(piece)
    def result(self):
        total=max(0,self.line-(self.last==b"\n")) if self.seen else 0
        return total,b"".join(self.parts).decode("utf-8-sig" if self.start==1 else "utf-8",errors="strict").replace("\r\n","\n").rstrip("\r")

def read(root,path,expected,start,end):
    sink=RangeSink(start,end)
    h,_,size=recovery.inspect_file(root,path,sink)
    if h!=expected:raise ValueError("STALE source")
    total,text=sink.result()
    return total,text,size
