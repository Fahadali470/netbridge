import os

import pytest

from netbridge.transfer.names import (
    candidates,
    finalize_unique,
    finalize_unique_rel,
    sanitize_filename,
    validate_rel_path,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\Windows\\system32\\evil.dll", "evil.dll"),
        ("/abs/path/file.txt", "file.txt"),
        ("a/b\\c.txt", "c.txt"),
        ("", "file"),
        (".", "file"),
        ("..", "file"),
        ("   ", "file"),
        ("...", "file"),
        ("name.txt.", "name.txt"),
        ("name.txt   ", "name.txt"),
        (" lead.txt", "lead.txt"),
        ("con", "_con"),
        ("CON.txt", "_CON.txt"),
        ("nul.tar.gz", "_nul.tar.gz"),
        ("COM1", "_COM1"),
        ("lpt9.log", "_lpt9.log"),
        ("console.txt", "console.txt"),
        ("com10", "com10"),
        ('a<b>c:d"e|f?g*h', "a_b_c_d_e_f_g_h"),
        ("tab\there\nnew\x00nul\x7f", "tab_here_new_nul_"),
        ("evil\u202efdp.exe", "evilfdp.exe"),
        ("cafe\u0301.txt", "caf\u00e9.txt"),  # NFC normalized
        (".hidden", ".hidden"),
    ],
)
def test_sanitize(raw, expected):
    assert sanitize_filename(raw) == expected


def test_truncation_keeps_extension_and_valid_utf8():
    n = sanitize_filename("x" * 400 + ".tar.gz")
    assert len(n.encode()) <= 255 and n.endswith(".gz")
    m = sanitize_filename("\u00e9" * 300 + ".txt")  # 2-byte chars, never cut mid-character
    assert len(m.encode()) <= 255 and m.endswith(".txt") and m.encode().decode() == m
    p = sanitize_filename("y" * 400)  # no extension
    assert len(p.encode()) == 255
    q = sanitize_filename("z" * 10 + "." + "e" * 300)  # absurd extension is treated as part of the name
    assert len(q.encode()) <= 255


def test_sanitized_names_never_contain_separators_or_controls():
    import random

    rnd = random.Random(1)
    alphabet = list("ab./\\:*?<>|\x00\x1f \u202e") + ["..", "con", "\u00e9"]
    for _ in range(3000):
        raw = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 30)))
        s = sanitize_filename(raw)
        assert s and s not in (".", "..") and "/" not in s and "\\" not in s
        assert not any(ord(c) < 32 for c in s) and not s.endswith((" ", "."))
        assert len(s.encode()) <= 255


def test_candidates():
    it = candidates("a.txt")
    assert [next(it) for _ in range(3)] == ["a.txt", "a (1).txt", "a (2).txt"]
    it = candidates("noext")
    assert [next(it) for _ in range(2)] == ["noext", "noext (1)"]
    it = candidates(".hidden")
    assert [next(it) for _ in range(2)] == [".hidden", ".hidden (1)"]


def test_finalize_unique_never_overwrites_and_is_case_insensitive(tmp_path):
    d = tmp_path / "dl"
    d.mkdir()
    (d / "A.TXT").write_text("old")
    tmp = tmp_path / "t1"
    tmp.write_text("new1")
    p1 = finalize_unique(tmp, d, "a.txt")
    assert p1.name == "a (1).txt" and p1.read_text() == "new1" and not tmp.exists()
    assert (d / "A.TXT").read_text() == "old"
    tmp2 = tmp_path / "t2"
    tmp2.write_text("new2")
    assert finalize_unique(tmp2, d, "A.txt").name == "A (2).txt"
    tmp3 = tmp_path / "t3"
    tmp3.write_text("x")
    assert finalize_unique(tmp3, d, "fresh.bin").name == "fresh.bin"
    assert sorted(os.listdir(d)) == ["A (2).txt", "A.TXT", "a (1).txt", "fresh.bin"]


def test_validate_rel_path_accepts_and_sanitizes():
    assert validate_rel_path("Docs/2026/report.pdf") == ("Docs", "2026", "report.pdf")
    assert validate_rel_path("Folder\\CON\\file.txt") == ("Folder", "_CON", "file.txt")


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "/abs/file.txt",
        "\\abs\\file.txt",
        "C:\\Windows\\system32\\cmd.exe",
        "../secret.txt",
        "a/../../secret.txt",
        "a/./b.txt",
        "a//b.txt",
        "a/b\x00c.txt",
        "a/" * 33 + "f.txt",
    ],
)
def test_validate_rel_path_rejects_traversal_and_unsafe(bad):
    with pytest.raises(ValueError):
        validate_rel_path(bad)


def test_finalize_unique_rel_creates_nested_dirs_and_refuses_symlinks(tmp_path):
    dl = tmp_path / "dl"
    t1 = tmp_path / "t1"
    t1.write_text("one")
    out1 = finalize_unique_rel(t1, dl, ("Folder", "Sub", "note.txt"))
    assert out1 == dl / "Folder" / "Sub" / "note.txt" and out1.read_text() == "one"

    t2 = tmp_path / "t2"
    t2.write_text("two")
    out2 = finalize_unique_rel(t2, dl, ("Folder", "Sub", "note.txt"))
    assert out2 == dl / "Folder" / "Sub" / "note (1).txt" and out2.read_text() == "two"

    # symlink in intermediate directory must be refused
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, dl / "Folder" / "sym")
    t3 = tmp_path / "t3"
    t3.write_text("evil")
    with pytest.raises(OSError):
        finalize_unique_rel(t3, dl, ("Folder", "sym", "evil.txt"))
    assert not list(outside.iterdir())
