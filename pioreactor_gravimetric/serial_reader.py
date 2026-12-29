from __future__ import annotations
import glob, json, os, select, termios, time
from dataclasses import dataclass
try:import fcntl
except ImportError:fcntl=None   # not on Linux (off-target tests)


def is_stable_path(port):
    """/dev/serial/by-id names survive re-enumeration (ttyACM0 -> ttyACM1); others do not."""
    return str(port).startswith('/dev/serial/by-id/')

@dataclass(frozen=True)
class Sample:
    t_monotonic: float
    raw: int
    seq: int
    device: str


def list_ports():
    seen=set(); out=[]
    for pat in ('/dev/serial/by-id/*','/dev/serial/by-path/*','/dev/ttyUSB*','/dev/ttyACM*'):
        for p in sorted(glob.glob(pat)):
            rp=os.path.realpath(p)
            if rp not in seen:
                seen.add(rp); out.append(p)
    return out


def resolve_port(port):
    if port != 'auto': return os.path.expanduser(port)
    ps=list_ports()
    if len(ps)!=1:
        raise RuntimeError(f'Expected exactly one USB serial device, found {ps}. Configure serial_port explicitly.')
    return ps[0]

class SerialJSON:
    def __init__(self, port='auto', baud=115200, device_id=None):
        if baud != 115200: raise ValueError('Firmware contract is 115200 baud')
        self.path=resolve_port(port); self.device_id=device_id
        self.fd=os.open(self.path, os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK)
        try:
            # exclusive use - a second process (e.g. a calibration run
            # while the job is running) gets EBUSY instead of silently splitting the data
            if fcntl is not None:
                try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise OSError(f'{self.path} is in use by another process (is gravimetric_feed running?)')
            attrs=termios.tcgetattr(self.fd)
            attrs[0]=0;attrs[1]=0;attrs[2]=termios.CS8|termios.CREAD|termios.CLOCAL;attrs[3]=0
            attrs[4]=termios.B115200;attrs[5]=termios.B115200
            attrs[6][termios.VMIN]=0;attrs[6][termios.VTIME]=0
            termios.tcsetattr(self.fd,termios.TCSANOW,attrs);termios.tcflush(self.fd,termios.TCIFLUSH)
        except BaseException:
            # never leak the descriptor (one per retry otherwise)
            os.close(self.fd);self.fd=None;raise
        self.buf=bytearray(); self.last_seq=None
        self.error_count=0; self.last_error=None; self.seq_gaps=0
        self.bad_lines=0; self._mismatch_run=0
    # a different device must be seen this many times IN A ROW before it is
    # fatal (one corrupted byte in the name used to stop measuring for good)
    MISMATCH_FATAL=20
    RAIL_HI=8388607; RAIL_LO=-8388608   # HX711 24-bit two's complement limits
    rail_hits=0
    def close(self):
        if self.fd is not None: os.close(self.fd);self.fd=None
    def __enter__(self):return self
    def __exit__(self,*a):self.close()
    def parse_line(self,line,t):
        """One serial line -> Sample or None. Never raises for a malformed line
        (counted in bad_lines); raises RuntimeError only for a persistent device mismatch."""
        try:d=json.loads(line.decode('ascii').strip())
        except Exception:
            if line.strip():self.bad_lines+=1
            return None
        if not isinstance(d,dict) or d.get('v')!=1:
            self.bad_lines+=1;return None
        if d.get('kind')=='error':
            # transient sensor errors (e.g. hx711_not_ready) are counted, not fatal;
            # missing samples leave gaps that the plateau fit tolerates
            self.error_count+=1;self.last_error=str(d.get('reason','Arduino sensor error'));return None
        if d.get('kind')!='sample':return None
        dev=str(d.get('device',''))
        if self.device_id and dev!=self.device_id:
            self._mismatch_run+=1;self.bad_lines+=1
            if self._mismatch_run>=self.MISMATCH_FATAL:
                raise RuntimeError(f'device mismatch: expected {self.device_id}, got {dev} ({self._mismatch_run} lines in a row)')
            return None
        try:
            seq=int(d['seq']);raw=int(d['raw'])
        except (KeyError,TypeError,ValueError):
            self.bad_lines+=1;return None
        self._mismatch_run=0
        if raw>=self.RAIL_HI or raw<=self.RAIL_LO:
            # a 24-bit ADC at full scale is a broken wire or a
            # saturated cell, not a mass. Counted as a sensor error, never a sample.
            self.error_count+=1;self.rail_hits+=1;self.last_error='hx711_rail';return None
        if self.last_seq is None:self.bad_lines=0      # opening the port resets the Arduino: about 1000 broken lines come first
        elif ((seq-self.last_seq)&0xffffffff)!=1:self.seq_gaps+=1
        self.last_seq=seq
        return Sample(t,raw,seq,dev)
    def read(self, timeout=.2):
        ready,_,_=select.select([self.fd],[],[],timeout)
        if not ready:return []
        b=os.read(self.fd,4096)
        if not b: raise OSError('USB serial disconnected')
        self.buf.extend(b); out=[]
        if len(self.buf)>16384:
            # no newline in 16 kB: garbage, not a reason to stop measuring
            self.buf.clear();self.bad_lines+=1;return []
        now=time.monotonic()
        while b'\n' in self.buf:
            line,_,rest=self.buf.partition(b'\n');self.buf=bytearray(rest)
            s=self.parse_line(line,now)
            if s is not None:out.append(s)
        return out
