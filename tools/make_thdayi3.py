"""產生 python/cinbase/cin/thdayi3.cin（泰瑞大易三碼）。

由 thdayi.cin（泰瑞大易四碼）轉換：四碼的字取前兩碼加最後一碼，三碼以下照舊。只收
基本漢字（U+4E00–U+9FFF），不收擴展 A 區；「=」開頭的標點由輸入法的大易符號功能處理。
同一個編碼有多個字時，dayi3.cin（大易三碼）同編碼的字照它的順序排前面，其餘照泰瑞的
順序，所以常用字的位置和大易三碼大致相同。

thdayi.cin 或 dayi3.cin 有修改時，在 repo 根目錄重新執行：
    python tools/make_thdayi3.py
"""

import os

CIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "python", "cinbase", "cin")

HEADER = """# 泰瑞大易三碼碼表
# 由 tools/make_thdayi3.py 從 thdayi.cin（泰瑞大易四碼）轉換，請勿直接修改。
# 編碼取四碼的前兩碼加最後一碼；同編碼的字先照 dayi3.cin（大易三碼）的順序排列。
# 原始資料來源：泰瑞版小小輸入法 (泰瑞大易四碼)，洪泰瑞，http://terryhung.pixnet.net/blog/
# 支援字集：CJK 基本漢字（20,902 字）
%gen_inp
%ename THDayi3
%cname 泰瑞大易三碼
%selkey 1234567890
"""


def read_cin(name):
    """(%keyname 區段的行, [(編碼, 字)])"""
    keynames, chardefs, section = [], [], None
    with open(os.path.join(CIN_DIR, name), encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line.startswith("%keyname") or line.startswith("%chardef"):
                section = None if line.endswith("end") else line.split()[0]
            elif section == "%keyname" and line:
                keynames.append(line)
            elif section == "%chardef" and line and not line.startswith("#"):
                parts = line.split()
                if len(parts) == 2:
                    chardefs.append((parts[0].lower(), parts[1]))
    return keynames, chardefs


def three_keys(code):
    return code if len(code) <= 3 else code[:2] + code[-1]


def build():
    keynames, terry = read_cin("thdayi.cin")
    order = {}
    for code, char in read_cin("dayi3.cin")[1]:
        chars = order.setdefault(code, [])
        if char not in chars:
            chars.append(char)
    table = {}
    for code, char in terry:
        if len(char) == 1 and "\u4e00" <= char <= "\u9fff":
            chars = table.setdefault(three_keys(code), [])
            if char not in chars:
                chars.append(char)
    lines = HEADER.splitlines() + ["%keyname begin"] + keynames + ["%keyname end", "%chardef begin"]
    for code, chars in table.items():
        first = [char for char in order.get(code, ()) if char in chars]
        lines += ["%s\t%s" % (code, char) for char in first + [c for c in chars if c not in first]]
    return "\n".join(lines + ["%chardef end"]) + "\n"


if __name__ == "__main__":
    with open(os.path.join(CIN_DIR, "thdayi3.cin"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(build())
