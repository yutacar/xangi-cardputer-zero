"""軽量な内蔵ローマ字 -> ひらがな変換モジュール（IME 不要・標準ライブラリのみ）。"""

from __future__ import annotations

# 3文字・2文字・1文字のローマ字 -> ひらがな変換テーブル
ROMAJI_TABLE: dict[str, str] = {
    # 母音
    "a": "あ", "i": "い", "u": "う", "e": "え", "o": "お",
    # か行
    "ka": "か", "ki": "き", "ku": "く", "ke": "け", "ko": "こ",
    "kya": "きゃ", "kyu": "きゅ", "kyo": "きょ",
    # さ行
    "sa": "さ", "si": "し", "shi": "し", "su": "す", "se": "せ", "so": "そ",
    "sya": "しゃ", "syu": "しゅ", "syo": "しょ",
    "sha": "しゃ", "shu": "しゅ", "sho": "しょ",
    # た行
    "ta": "た", "ti": "ち", "chi": "ち", "tu": "つ", "tsu": "つ", "te": "て", "to": "と",
    "tya": "ちゃ", "tyu": "ちゅ", "tyo": "ちょ",
    "cha": "ちゃ", "chu": "ちゅ", "cho": "ちょ",
    # な行
    "na": "な", "ni": "に", "nu": "ぬ", "ne": "ね", "no": "の",
    "nya": "にゃ", "nyu": "にゅ", "nyo": "にょ",
    # は行
    "ha": "は", "hi": "ひ", "hu": "ふ", "fu": "ふ", "he": "へ", "ho": "ほ",
    "hya": "ひゃ", "hyu": "ひゅ", "hyo": "ひょ",
    "fa": "ふぁ", "fi": "ふぃ", "fe": "ふぇ", "fo": "ふぉ",
    # ま行
    "ma": "ま", "mi": "み", "mu": "む", "me": "め", "mo": "も",
    "mya": "みゃ", "myu": "みゅ", "myo": "みょ",
    # や行
    "ya": "や", "yu": "ゆ", "yo": "よ",
    # ら行
    "ra": "ら", "ri": "り", "ru": "る", "re": "れ", "ro": "ろ",
    "rya": "りゃ", "ryu": "りゅ", "ryo": "りょ",
    # わ行・ん
    "wa": "わ", "wo": "を", "nn": "ん", "n'": "ん",
    # が行
    "ga": "が", "gi": "ぎ", "gu": "ぐ", "ge": "げ", "go": "ご",
    "gya": "ぎゃ", "gyu": "ぎゅ", "gyo": "ぎょ",
    # ざ行
    "za": "ざ", "zi": "じ", "ji": "じ", "zu": "ず", "ze": "ぜ", "zo": "ぞ",
    "zya": "じゃ", "zyu": "じゅ", "zyo": "じょ",
    "ja": "じゃ", "ju": "じゅ", "jo": "じょ",
    # だ行
    "da": "だ", "di": "ぢ", "du": "づ", "de": "で", "do": "ど",
    # ば行
    "ba": "ば", "bi": "び", "bu": "ぶ", "be": "べ", "bo": "ぼ",
    "bya": "びゃ", "byu": "びゅ", "byo": "びょ",
    # ぱ行
    "pa": "ぱ", "pi": "ぴ", "pu": "ぷ", "pe": "ぺ", "po": "ぽ",
    "pya": "ぴゃ", "pyu": "ぴゅ", "pyo": "ぴょ",
    # 小文字
    "la": "ぁ", "li": "ぃ", "lu": "ぅ", "le": "ぇ", "lo": "ぉ",
    "xa": "ぁ", "xi": "ぃ", "xu": "ぅ", "xe": "ぇ", "xo": "ぉ",
    "lya": "ゃ", "lyu": "ゅ", "lyo": "ょ",
    "xya": "ゃ", "xyu": "ゅ", "xyo": "ょ",
    "ltu": "っ", "ltsu": "っ", "xtu": "っ", "xtsu": "っ",
    # 記号
    "-": "ー", ",": "、", ".": "。", "?": "？", "!": "！",
}

ROMAJI_PREFIXES: set[str] = set()
for _key in ROMAJI_TABLE:
    for _i in range(1, len(_key)):
        ROMAJI_PREFIXES.add(_key[:_i])

CONSONANTS_FOR_SOKUON = set("bcdfghjklmpqrstvwxyz")


def hiragana_to_katakana(text: str) -> str:
    """文字列内のひらがな（ぁ〜ゖ）をカタカナ（ァ〜ヶ）へ変換する。"""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x3041 <= code <= 0x3096:
            out.append(chr(code + 0x60))
        else:
            out.append(ch)
    return "".join(out)


class RomajiBuffer:
    """1文字ずつ受け取り、確定済みひらがなと未確定ローマ字バッファを管理する。"""

    def __init__(self) -> None:
        self.pending: str = ""

    def feed(self, ch: str) -> str:
        """1文字を入力し、確定した文字列を返す。"""
        if not ch:
            return ""
        lower = ch.lower()
        committed = ""

        # 「n」の後に母音・y・n・' 以外が来たら「ん」として確定する
        if self.pending == "n" and lower not in ("a", "i", "u", "e", "o", "y", "n", "'"):
            committed += "ん"
            self.pending = ""

        # 同じ子音が連続したら促音「っ」にする（例: kk -> っ + k）
        if len(self.pending) == 1 and self.pending == lower and lower in CONSONANTS_FOR_SOKUON:
            committed += "っ"
            self.pending = lower
            return committed

        candidate = self.pending + lower

        # 完全一致で確定
        if candidate in ROMAJI_TABLE:
            committed += ROMAJI_TABLE[candidate]
            self.pending = ""
            return committed

        # 今後の入力で一致する可能性があるなら保留
        if candidate in ROMAJI_PREFIXES:
            self.pending = candidate
            return committed

        # 一致しなくなった場合は保留分を吐き出して新しい文字だけで再判定
        if self.pending:
            committed += self.pending
            self.pending = ""
            if lower in ROMAJI_TABLE:
                committed += ROMAJI_TABLE[lower]
                return committed
            if lower in ROMAJI_PREFIXES:
                self.pending = lower
                return committed

        committed += ch
        return committed

    def backspace(self) -> bool:
        """未確定バッファから1文字消す。消せた場合は True を返す。"""
        if self.pending:
            self.pending = self.pending[:-1]
            return True
        return False

    def flush(self) -> str:
        """送信時やモード切替時に未確定バッファを確定文字列として取り出す。"""
        if not self.pending:
            return ""
        out = "ん" if self.pending == "n" else self.pending
        self.pending = ""
        return out

    def clear(self) -> None:
        """未確定バッファを空にする。"""
        self.pending = ""
