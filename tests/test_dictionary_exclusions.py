"""人名、中國相關、國民黨相關、粗話、性相關與貶低人的詞從內建詞庫刪除（使用者要求，
2026-12-08、2026-12-09）。

清單在 tools/dictionary_exclusions.txt（4,561 個詞，分人名、中國地名、大陸用語、
中共政治、中國歷史、國民黨相關、粗話、性相關、台聯台獨綠營、貶低人的詞十類）。新酷音的 tsi.dat 由 tools/build_libchewing.ps1 建置時排除，
大易、酷倉的聯想詞 phrase.json 直接刪掉。這裡檢查兩份詞庫都不含這些詞，
免得重新產生詞庫時又帶回來。
"""

import json
import os
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.path.pardir))
EXCLUSIONS = os.path.join(ROOT, "tools", "dictionary_exclusions.txt")
PHRASE_JSON = os.path.join(ROOT, "python", "cinbase", "data", "phrase.json")
TSI_DAT = os.path.join(ROOT, "python", "libchewing", "data", "tsi.dat")
TSI_CSV = os.path.join(ROOT, "libchewing", "data", "dict", "chewing", "tsi.csv")


def excluded_words():
    with open(EXCLUSIONS, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip() and not line.startswith("#")]


class DictionaryExclusionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.words = excluded_words()

    def test_list(self):
        self.assertEqual(len(self.words), 4561)
        self.assertEqual(len(self.words), len(set(self.words)))
        self.assertTrue(all(len(w) >= 2 for w in self.words))  # 單字不刪
        # 一般詞、台灣地名與台灣的路名、學校、機構、醫學用詞照留
        for kept in ("王子", "陳列", "林園", "台北", "高雄", "北平西路", "東吳大學", "中國時報",
                     "陰道", "睪丸", "勃起", "懷孕",  # 醫學用詞全部保留
                     # 也有中性用法（歷史、民間故事、醫學、日常）的詞保留
                     "啞巴", "瞎子", "聾子", "侏儒", "生番", "熟番", "暴發戶", "書呆子"):
            self.assertNotIn(kept, self.words)

    def test_phrase_json_has_none_of_them(self):
        with open(PHRASE_JSON, encoding="utf-8") as f:
            chardefs = json.load(f)["chardefs"]
        phrases = {lead + ending for lead, endings in chardefs.items() for ending in endings}
        self.assertEqual(sorted(phrases.intersection(self.words)), [])

    @unittest.skipUnless(os.path.exists(TSI_CSV), "libchewing submodule is not checked out")
    def test_tsi_dat_has_none_of_them(self):
        # tsi.dat 裡的詞是 UTF-8 原文；被刪的詞若還是某個保留詞的一部分（濟南路、毛遂自薦），
        # 位元組仍會出現，這種跳過
        excluded = set(self.words)
        with open(TSI_CSV, encoding="utf-8") as f:
            kept = "\n".join(w for w in (line.split(",")[0] for line in f if not line.startswith("#"))
                             if w not in excluded)
        with open(TSI_DAT, "rb") as f:
            data = f.read()
        present = [w for w in self.words if w not in kept and w.encode("utf-8") in data]
        self.assertEqual(present, [])


if __name__ == "__main__":
    unittest.main()
