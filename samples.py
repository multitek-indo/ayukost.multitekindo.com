"""Fictional occupants for an optional visual test. Never enable demo data implicitly."""
from datetime import timedelta

from billing import ROOM_COUNT, details
from storage import log

NAMES = """Alya Putri|Rizky Aditya|Nadia Safira|Dimas Pratama|Bima Surya|Rani Lestari|Eka Putra|Fajar Ramadhan|Sarah Amelia|Kevin Wijaya|Bayu Aji|Intan Permata|Yusuf Ihsan|Vina Wati|Arif Setiawan|Fitri Laila|Putra Budi|Raka Johan|Maya Sari|Nisa Putri|Ayu Sekar|Yudi Nugraha|Adelia Salma|Dinda Kartika|Devi Ananda|Wawan Cipta|Yanti Pratiwi|Ika Putri|Rio Mahendra|Ari Wibowo|Vera Dwi|Diana Sari|Faisal Budi|Zaki Akbar|Tia Safitri|Ardi Rahman|Nina Febriani|Hadi Kurnia|Reza Fahmi|Indah Putri|Farah Aini|Yana Wirawan|Ega Putra|Arifin Yusuf|Galih Hadi|Anton Yudi|Joko Hartono|Desi Wati|Nabila Sari|Fani Agung|Rian Akbar|Rini Wulan|Deni Putra|Santi Dewi|Gilang Saputra|Agus Dwi|Panji Aji|Dian Kurnia|Rika Sari|Citra Puspita""".split("|")


def load(con, day, actor):
    if con.execute("SELECT 1 FROM rooms WHERE start IS NOT NULL").fetchone():
        return False
    for i in range(1, ROOM_COUNT + 1):
        if i in (6, 14, 20, 32, 38, 45, 53, 59):
            continue
        paid, grace = 1, 3
        if i in (8, 24, 47):
            start, paid = day - timedelta(days={8: 5, 24: 4, 47: 3}[i]), 0
        elif i in (3, 17, 29, 36, 52):
            start, paid = day - timedelta(days=i % 3), 0
        else:
            start = day - timedelta(days=(i * 7) % 27)
        state = details(dict(start=str(start), paid=paid, grace=grace), day)["state"]
        con.execute("""UPDATE rooms SET tenant=?,start=?,grace=?,paid=?,version=version+1,
                       last_state=?,sample=1 WHERE id=?""",
                    (NAMES[i - 1], str(start), grace, paid, state, i))
    log(con, actor, "Data contoh dimuat ke 52 kamar")
    return True
