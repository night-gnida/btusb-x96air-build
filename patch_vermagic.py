import sys
import struct

MAGIC = b"\x7fELF"
VERMAGIC_DEFAULT = "4.9.y SMP preempt mod_unload modversions ARMv7"
MODINFO = ".modinfo"

def u32(data, off):
    return struct.unpack_from("<I", data, off)[0]

def section_map(data):
    if data[:4] != MAGIC:
        raise SystemExit("not ELF")
    if data[4] != 1 or data[5] != 1:
        raise SystemExit("need ELF32 LSB")
    e_shoff = u32(data, 32)
    e_shentsize = struct.unpack_from("<H", data, 46)[0]
    e_shnum = struct.unpack_from("<H", data, 48)[0]
    e_shstrndx = struct.unpack_from("<H", data, 50)[0]
    soff = e_shoff + e_shstrndx * e_shentsize
    stbl_off = u32(data, soff + 16)
    stbl_size = u32(data, soff + 20)
    stbl = data[stbl_off:stbl_off + stbl_size]
    out = {}
    for i in range(e_shnum):
        base = e_shoff + i * e_shentsize
        name_off = u32(data, base)
        sec_off = u32(data, base + 16)
        sec_size = u32(data, base + 20)
        name = stbl[name_off:].split(b"\x00")[0].decode("latin1", "replace")
        out[name] = (sec_off, sec_size)
    return out

def find_vermagic_field(data, sec):
    off, size = sec
    block = data[off:off + size]
    key = b"vermagic="
    start = block.find(key)
    if start < 0:
        return None
    end = block.find(b"\x00", start)
    if end < 0:
        end = off + size
    field_start = off + start
    field_end = off + end
    return field_start, field_end

def patch_file(path, new_vermagic):
    data = bytearray(open(path, "rb").read())
    sections = section_map(data)
    if MODINFO not in sections:
        print("  no .modinfo section: skip")
        return 1
    sec = sections[MODINFO]
    hit = find_vermagic_field(data, sec)
    if hit is None:
        print("  no vermagic= field in .modinfo: skip")
        return 1
    fstart, fend = hit
    old_bytes = bytes(data[fstart:fend])
    old_field = old_bytes[len(b"vermagic="):].decode("latin1", "replace").rstrip()
    new_bytes = b"vermagic=" + new_vermagic.encode("latin1")
    field_len = fend - fstart
    if len(new_bytes) > field_len:
        print("  FAIL: new vermagic too long for field (" + str(len(new_bytes)) + " > " + str(field_len) + "): " + new_vermagic)
        print("  use a shorter --vermagic value matching the old field length")
        return 1
    padded = new_bytes + b"\x00" * (field_len - len(new_bytes))
    if bytes(data[fstart:fend]) == padded[: len(old_bytes)] and new_vermagic == old_field:
        print("  vermagic already correct: " + old_field)
        return 0
    data[fstart:fstart + field_len] = padded
    out = bytes(data)
    if len(out) != len(open(path, "rb").read()):
        raise SystemExit("size changed, refusing to write")
    open(path, "wb").write(out)
    print("  patched vermagic: " + old_field + " -> " + new_vermagic)
    return 0

def main(argv):
    new = VERMAGIC_DEFAULT
    files = []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--vermagic" and i + 1 < len(argv):
            new = argv[i + 1]
            i += 1
        else:
            files.append(a)
        i += 1
    if not files:
        print("usage: patch_vermagic.py [--vermagic STRING] file.ko ...")
        return 2
    worst = 0
    for f in files:
        try:
            print("== " + f)
            r = patch_file(f, new)
        except Exception as e:
            print("  ERROR " + repr(e))
            r = 1
        if r > worst:
            worst = r
    return worst

if __name__ == "__main__":
    sys.exit(main(sys.argv))