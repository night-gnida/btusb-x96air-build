import sys
import os
import struct

MAGIC = b"\x7fELF"
VERMAGIC_TARGET = "4.9.y SMP preempt mod_unload modversions ARMv7"
EXPECT_MODULE_LAYOUT_CRC = 0xEB85C1AD
REC_SIZE = 16

def u32(data, off):
    return struct.unpack_from("<I", data, off)[0]

def elf_sections(data):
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
    order = []
    for i in range(e_shnum):
        base = e_shoff + i * e_shentsize
        name_off = u32(data, base)
        sec_off = u32(data, base + 16)
        sec_size = u32(data, base + 20)
        name = stbl[name_off:].split(b"\x00")[0].decode("latin1", "replace")
        out[name] = (sec_off, sec_size)
        order.append(name)
    return out, order

def parse_vermagic(data, sections):
    sec = sections.get(".modinfo")
    if not sec:
        return None
    off, size = sec
    block = data[off:off + size]
    for part in block.split(b"\x00"):
        if part.startswith(b"vermagic="):
            return part[len(b"vermagic="):].decode("latin1", "replace").rstrip()
    return None

def scan_versions(data, sections):
    sec = sections.get("__versions")
    if not sec:
        return None
    off, size = sec
    if size % REC_SIZE != 0:
        return {"size": size, "n_records": None, "n_zero_named": None, "n_empty_slots": None, "by_name": {}}
    raw = data[off:off + size]
    n_records = size // REC_SIZE
    n_zero_named = 0
    n_empty_slots = 0
    by_name = {}
    for i in range(n_records):
        base = i * REC_SIZE
        crc = u32(raw, base)
        name = raw[base + 4:base + REC_SIZE].split(b"\x00")[0].decode("latin1", "replace")
        if name == "":
            n_empty_slots += 1
            continue
        if crc == 0:
            n_zero_named += 1
        by_name[name] = crc
    return {"size": size, "n_records": n_records, "n_zero_named": n_zero_named, "n_empty_slots": n_empty_slots, "by_name": by_name}

def crc_for(versions, wanted):
    for name, crc in versions["by_name"].items():
        if name.startswith(wanted[:12]) or wanted.startswith(name[:12]):
            return crc
    return None

def report(path, expect_crc, strict):
    data = open(path, "rb").read()
    print("== " + path + " size=" + str(len(data)))
    try:
        sections, order = elf_sections(data)
    except SystemExit as e:
        print("  " + str(e))
        return 1
    for name in [".modinfo", ".gnu.linkonce.this_module", "__versions", ".note.gnu.build-id"]:
        mark = "present" if name in sections else "absent"
        extra = ""
        if name in sections:
            extra = " off=" + str(sections[name][0]) + " size=" + str(sections[name][1])
        print("  section " + name + ": " + mark + extra)
    vm = parse_vermagic(data, sections)
    vm_show = vm if vm else "(none)"
    vm_match = vm == VERMAGIC_TARGET
    print("  vermagic: " + vm_show)
    print("  vermagic matches target: " + str(vm_match))
    v = scan_versions(data, sections)
    if v is None:
        print("  __versions: absent")
    else:
        print("  __versions size=" + str(v["size"]) + " records=" + str(v["n_records"]) + " zero-crc-named=" + str(v["n_zero_named"]) + " empty-slots=" + str(v["n_empty_slots"]))
        mlc = crc_for(v, "module_layout")
        if mlc is not None:
            print("  module_layout crc: " + hex(mlc) + " expected: " + hex(expect_crc) + " match: " + str(mlc == expect_crc))
        for probe in ["module_layout", "usb_register_driver", "hci_register_dev", "btbcm_patchram", "btintel"]:
            c = crc_for(v, probe)
            if c is not None:
                print("    crc " + probe + ": " + hex(c))
    bad = 0
    if strict:
        if not vm_match:
            print("  STRICT FAIL: vermagic mismatch")
            bad += 1
        if v is not None and v["n_zero_named"] is not None and v["n_zero_named"] > 0:
            print("  STRICT FAIL: __versions has " + str(v["n_zero_named"]) + " records with crc==0 (Module.symvers incomplete)")
            bad += 1
        if v is not None:
            mlc2 = crc_for(v, "module_layout")
            if mlc2 is None:
                print("  STRICT FAIL: module_layout record missing in __versions")
                bad += 1
            elif mlc2 != expect_crc:
                print("  STRICT FAIL: module_layout crc " + hex(mlc2) + " != expected " + hex(expect_crc) + " (struct module crc mismatch: tree not matching this device)")
                bad += 1
    print("  result: " + ("FAIL" if bad else "OK"))
    return bad

def main(argv):
    strict = False
    expect = EXPECT_MODULE_LAYOUT_CRC
    files = []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--strict":
            strict = True
        elif a == "--expect-module-layout-crc" and i + 1 < len(argv):
            expect = int(argv[i + 1], 0)
            i += 1
        else:
            files.append(a)
        i += 1
    if not files:
        print("usage: check_ko.py [--strict] [--expect-module-layout-crc 0x...] file.ko ...")
        return 2
    worst = 0
    for f in files:
        try:
            r = report(f, expect, strict)
        except Exception as e:
            print("== " + f + " ERROR " + repr(e))
            r = 1
        if r > worst:
            worst = r
    return worst

if __name__ == "__main__":
    sys.exit(main(sys.argv))