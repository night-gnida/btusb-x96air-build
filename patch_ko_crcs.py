import os, struct, sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REC_SIZE = 64


def u32(data, off):
    return struct.unpack_from("<I", data, off)[0]


def elf_sections(data):
    if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 1:
        raise SystemExit("not ELF32 LSB")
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
        name = stbl[u32(data, base):].split(b"\x00")[0].decode("latin1", "replace")
        out[name] = (u32(data, base + 16), u32(data, base + 20))
    return out


def load_map(path):
    m = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            m[parts[0]] = int(parts[1], 16)
    return m


def scan_versions(data, sections):
    sec = sections.get("__versions")
    if sec is None:
        return None
    off, size = sec
    if size % REC_SIZE != 0:
        return None
    n = size // REC_SIZE
    recs = []
    for i in range(n):
        base = off + i * REC_SIZE
        crc = u32(data, base)
        name = data[base + 4:base + REC_SIZE].split(b"\x00")[0].decode("latin1", "replace")
        recs.append((base, name, crc))
    return recs


def main(argv):
    verify = False
    in_place = False
    args = []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--verify":
            verify = True
        elif a == "--in-place":
            in_place = True
        else:
            args.append(a)
        i += 1
    if len(args) < 2:
        print("usage: patch_ko_crcs.py [--verify] [--in-place] <map.txt> <file.ko> [out.ko]")
        return 2
    map_path = args[0]
    ko_path = args[1]
    out_path = args[2] if len(args) > 2 else (ko_path if in_place else ko_path + ".patched")

    cmap = load_map(map_path)
    print("map %s: %d entries" % (map_path, len(cmap)))
    d = open(ko_path, "rb").read()
    sections = elf_sections(d)
    if "__versions" not in sections:
        print("FAIL: no __versions section in %s (sections: %s)" % (ko_path, sorted(sections)))
        return 1
    recs = scan_versions(d, sections)
    if recs is None:
        print("FAIL: __versions size not multiple of 64")
        return 1
    print("__versions records: %d" % len(recs))

    replaced = 0
    matched = 0
    missing = []
    out = bytearray(d)
    for base, name, crc in recs:
        if name not in cmap:
            if name not in missing:
                missing.append(name)
            continue
        target = cmap[name]
        if crc == target:
            matched += 1
            continue
        struct.pack_into("<I", out, base, target)
        replaced += 1

    print("  replaced=%d matched=%d missing=%d" % (replaced, matched, len(missing)))
    if missing:
        print("  symbols not in map (keep build-tree CRC): %s" % ", ".join(sorted(missing)[:40]))

    if verify:
        print("VERIFY %s" % ko_path)
        print("  result: %s" % ("OK" if replaced == 0 else "MISMATCH - %d records differ from map" % replaced))
        return 0 if replaced == 0 else 1

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(bytes(out))
    print("PATCH %s -> %s (%d bytes written)" % (ko_path, out_path, len(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
