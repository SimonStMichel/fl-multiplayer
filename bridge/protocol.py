"""Wire formats shared by the bridge and the tests.

FL <-> bridge: SysEx messages carrying 7-bit ASCII text, split into chunks.
    F0 7D 46 4D <seq_hi> <seq_lo> <index> <count> <ascii text...> F7
The text is tab-separated: "set<TAB>key<TAB>value<TAB>meta", "ctx<TAB>...", etc.
This must stay in step with fl_scripts/device_FLMultiplayer.py, which carries
its own copy because FL's Python can't import from here.

Notes files (exchange folder, written by the piano roll scripts and the bridge):
    ppq<TAB><ppq>                  (push.txt)
    from<TAB><ppq><TAB><label>     (pull.txt), or "none"
    one line per note: number time length velocity pan release color fcut fres pitchofs slide porta
    end
"""

SYSEX_HEAD = bytes([0xF0, 0x7D, 0x46, 0x4D])
SEP = "\t"
CHUNK = 200


def clean(text):
    return "".join(" " if c in "\t\r\n" else (c if ord(c) < 128 else "?") for c in str(text))


class SysexCodec:
    def __init__(self):
        self.seq = 0
        self.parts = {}

    def encode(self, text):
        """Returns a list of SysEx byte strings (each including F0 ... F7)."""
        data = text.encode("ascii", "replace")
        chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)] or [b""]
        if len(chunks) > 127:
            raise ValueError("message too long for SysEx transport")
        self.seq = (self.seq + 1) % 16384
        return [
            SYSEX_HEAD + bytes([self.seq >> 7, self.seq & 0x7F, i, len(chunks)]) + c + bytes([0xF7])
            for i, c in enumerate(chunks)
        ]

    def decode(self, data):
        """Feed one SysEx message; returns the full text once complete, else None."""
        data = bytes(data)
        if len(data) < 9 or data[:4] != SYSEX_HEAD:
            return None
        seq = (data[4] << 7) | data[5]
        idx, count = data[6], data[7]
        parts = self.parts.setdefault(seq, {})
        parts[idx] = data[8:-1].decode("ascii", "replace")
        if len(parts) < count:
            return None
        del self.parts[seq]
        return "".join(parts[i] for i in range(count))


def read_push_file(text):
    """Parses push.txt. Returns (ppq, note_lines) or None if incomplete."""
    lines = text.splitlines()
    if len(lines) < 2 or lines[-1] != "end" or not lines[0].startswith("ppq\t"):
        return None
    return int(lines[0].split("\t")[1]), lines[1:-1]


def make_pull_file(ppq, label, note_lines):
    if ppq is None:
        return "none\nend\n"
    return "\n".join([SEP.join(("from", str(ppq), clean(label)))] + list(note_lines) + ["end"]) + "\n"
