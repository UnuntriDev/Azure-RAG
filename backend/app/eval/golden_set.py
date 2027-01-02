"""Golden eval set: questions about the fictional documents in `corpus/`.

The company and its data are invented, so the model cannot answer from what it already knows.
"""

from pydantic import BaseModel


class GoldenQuestion(BaseModel):
    question: str
    ground_truth: str
    # Files that hold the answer, each with a phrase from the right fragment. Empty: the corpus has
    # no answer and the app has to say so.
    evidence: dict[str, str] = {}
    # Regular expressions that must all match the answer. See `metrics.correct`.
    expected: tuple[str, ...] = ()


_RULES = "regulamin-pracy.docx"
_BEECH = "umowa-dostawy-tartak-bukowina.docx"
_OAK = "umowa-dostawy-drewpol-wschod.docx"
_PRICES = "cennik-2026.xlsx"
_ORDERS = "zamowienia-2026-q1.csv"
_SAW = "instrukcja-pily-formatowej.pdf"


def _q(question: str, truth: str, source: str, evidence: str, *expected: str) -> GoldenQuestion:
    return GoldenQuestion(
        question=question, ground_truth=truth, evidence={source: evidence}, expected=expected
    )


GOLDEN: list[GoldenQuestion] = [
    # One fact from a Word file with sections
    _q(
        "Ile dni w miesiącu pracownik biura może pracować zdalnie?",
        "Pracownik biura może pracować zdalnie do 6 dni w miesiącu.",
        _RULES,
        "do 6 dni w miesiącu",
        "6 dni",
    ),
    _q(
        "W jakich godzinach pracuje druga zmiana na hali?",
        "Druga zmiana pracuje od 14:00 do 22:00.",
        _RULES,
        "druga od 14:00 do 22:00",
        "14",
        "22",
    ),
    _q(
        "Komu zgłosić wypadek przy pracy i pod jaki numer?",
        "Wypadek zgłasza się brygadziście, a potem specjalistce BHP Halinie Wronie, numer 214.",
        _RULES,
        "numer wewnętrzny 214",
        "Wron",
        "214",
    ),
    _q(
        "Do kiedy zamyka się plan urlopów na następny rok?",
        "Plan urlopów zamyka się 15 grudnia.",
        _RULES,
        "zamyka się 15 grudnia",
        "15 grudnia",
    ),
    _q(
        "Jaka jest maksymalna liczba nadgodzin w roku na osobę?",
        "Limit nadgodzin wynosi 180 godzin w roku na osobę.",
        _RULES,
        "180 godzin w roku",
        "180",
    ),
    _q(
        "Jak często wymienia się ochronniki słuchu?",
        "Ochronniki słuchu wymienia się co 6 miesięcy.",
        _RULES,
        "ochronniki słuchu co 6 miesięcy",
        "(6|sześć) miesięcy",
    ),
    _q(
        "Ile firma dopłaca do obiadów?",
        "Dofinansowanie do obiadów wynosi 14 zł dziennie.",
        _RULES,
        "14 zł dziennie",
        "14 zł",
    ),
    _q(
        "Do jakiej kwoty zwracany jest hotel w podróży służbowej po Polsce?",
        "Nocleg w Polsce jest zwracany do kwoty 320 zł za dobę.",
        _RULES,
        "320 zł za dobę",
        "320",
    ),
    _q(
        "Od jakiej kwoty szkolenia trzeba podpisać lojalkę?",
        "Szkolenie powyżej 1500 zł wymaga umowy lojalnościowej na 12 miesięcy.",
        _RULES,
        "powyżej 1500 zł",
        "1500",
    ),
    _q(
        "Gdzie w firmie jest defibrylator?",
        "Defibrylator wisi obok portierni.",
        _RULES,
        "Defibrylator wisi",
        "portierni",
    ),
    # Two contracts with the same sections and different values
    _q(
        "Jaki termin płatności obowiązuje w umowie z Tartakiem Bukowina?",
        "Termin płatności w umowie z Tartakiem Bukowina wynosi 30 dni.",
        _BEECH,
        "Termin płatności wynosi 30 dni",
        "30 dni",
    ),
    _q(
        "Jaki termin płatności obowiązuje w umowie z Drewpolem?",
        "Termin płatności w umowie z Drewpol Wschód wynosi 45 dni.",
        _OAK,
        "Termin płatności wynosi 45 dni",
        "45 dni",
    ),
    _q(
        "Ile kosztuje metr sześcienny tarcicy dębowej?",
        "Tarcica dębowa od Drewpol Wschód kosztuje 3460 zł netto za metr sześcienny.",
        _OAK,
        "3460 zł",
        "3460",
    ),
    _q(
        "Jaką karę za dzień opóźnienia płaci Tartak Bukowina?",
        "Tartak Bukowina płaci 0,5% wartości zamówienia za każdy dzień opóźnienia.",
        _BEECH,
        "karę 0,5%",
        "0,5 ?%",
    ),
    _q(
        "Jaki jest okres wypowiedzenia umowy z firmą Drewpol Wschód?",
        "Okres wypowiedzenia umowy z Drewpol Wschód wynosi sześć tygodni.",
        _OAK,
        "sześciotygodniowego",
        "(6|sześć|sześciu) tygodni|sześciotygodniow",
    ),
    _q(
        "Ile dni mamy na zgłoszenie wady drewna kupionego w Tartaku Bukowina?",
        "Wady drewna z Tartaku Bukowina zgłasza się w ciągu 14 dni od odbioru.",
        _BEECH,
        "w ciągu 14 dni od odbioru",
        "14 dni",
    ),
    _q(
        "Jakie jest minimalne zamówienie u Drewpolu?",
        "Minimalne zamówienie u Drewpol Wschód to 5 m³.",
        _OAK,
        "Minimalne zamówienie to 5 m³",
        "5 ?(m³|m3|metr)",
    ),
    _q(
        "Kto prowadzi umowę po stronie dostawcy tarcicy bukowej?",
        "Umowę po stronie Tartaku Bukowina prowadzi Olgierd Pazdan.",
        _BEECH,
        "Olgierd Pazdan",
        "Pazdan",
    ),
    GoldenQuestion(
        question="Porównaj ceny tarcicy bukowej i dębowej w umowach z dostawcami.",
        ground_truth="Tarcica bukowa kosztuje 2180 zł, a dębowa 3460 zł netto za metr sześcienny.",
        evidence={_BEECH: "2180 zł", _OAK: "3460 zł"},
        expected=(r"buk\D*2180", r"dęb\D*3460"),  # each price with its own wood
    ),
    # Rows of a spreadsheet and a CSV file
    _q(
        "Ile kosztuje stół Halny z dębu?",
        "Stół Halny z dębu kosztuje 5602 zł netto.",
        _PRICES,
        "Kod: SJ-104",
        "5602",
    ),
    _q(
        "Jaki jest czas realizacji szafy Morskie Oko z buku?",
        "Szafa Morskie Oko z buku ma czas realizacji 45 dni.",
        _PRICES,
        "Kod: SJ-113",
        "45",
    ),
    _q(
        "Jak długa jest gwarancja na łóżko Hala?",
        "Gwarancja na łóżko Hala wynosi 60 miesięcy.",
        _PRICES,
        "Kod: SJ-115",
        "60",
    ),
    _q(
        "Jaki produkt ma kod SJ-117 i ile kosztuje?",
        "Kod SJ-117 to biurko Szałas z buku za 2240 zł netto.",
        _PRICES,
        "Kod: SJ-117",
        "Szałas",
        "2240",
    ),
    _q(
        "Ile kosztuje transport do klienta oddalonego o 200 km?",
        "Transport na 200 km (strefa C, 151-400 km) kosztuje 459 zł netto.",
        _PRICES,
        "151-400",
        "459",
    ),
    _q(
        "Kto złożył zamówienie Z/042/2026 i co zamówił?",
        "Zamówienie Z/042/2026 złożyło Przedszkole Sówka: 4 sztuki łóżka Hala z dębu.",
        _ORDERS,
        "Z/042/2026",
        "Sówka",
        "Hala",
    ),
    _q(
        "Jaki status ma zamówienie Z/088/2026?",
        "Zamówienie Z/088/2026 jest zrealizowane.",
        _ORDERS,
        # Not the number: the fragment before it has that too, but cuts this row short. The client
        # tells it from Z/065/2026, which has the same product, value and status.
        "Klient: Restauracja Koliba | Kod produktu: SJ-114 | Produkt: Szafa Morskie Oko (dąb) "
        "| Sztuk: 7 | Wartość netto zł: 65961 | Status: zrealizowane",
        "zrealizowane",
    ),
    _q(
        "Jaka jest wartość zamówienia Z/063/2026?",
        "Zamówienie Z/063/2026 ma wartość 50544 zł netto.",
        _ORDERS,
        "Z/063/2026",
        "50544",
    ),
    # A PDF manual
    _q(
        "Co oznacza kod błędu E11 na pile formatowej?",
        "Kod E11 oznacza przegrzanie silnika: maszynę wyłącza się na co najmniej 30 minut.",
        _SAW,
        "Kod E11",
        "przegrzanie",
        "30 minut",
    ),
    _q(
        "Jakie obroty ustawić na pile do płyty laminowanej?",
        "Do płyty laminowanej ustawia się 5600 obr./min.",
        _SAW,
        "5600 obr",
        "5600",
    ),
    _q(
        "Co ile godzin smarować prowadnice piły i czym?",
        "Prowadnice smaruje się co 100 godzin olejem maszynowym klasy VG 68.",
        _SAW,
        "co 100 godzin",
        "100",
        "VG ?68",
    ),
    _q(
        "Jaki przepływ powietrza musi mieć odciąg trocin?",
        "Wymagany przepływ powietrza to 1150 m³/h.",
        _SAW,
        "1150",
        "1150",
    ),
    _q(
        "Jakim momentem dokręcać śruby tarczy piły?",
        "Śruby mocujące tarczę dokręca się momentem 25 Nm.",
        _SAW,
        "25 Nm",
        "25 ?Nm",
    ),
    # Not in the corpus, although it sounds as if it could be
    *(
        GoldenQuestion(question=question, ground_truth="Dokumenty nie zawierają tej informacji.")
        for question in (
            "Ile wynosi premia roczna dla pracowników hali?",
            "Jaki jest numer konta bankowego Tartaku Bukowina?",
            "Ile kosztuje krzesło Redyk z orzecha?",
            "Kto jest prezesem Stolarni Jodłowej?",
            "Jakie ciśnienie powietrza jest potrzebne w lakierni?",
            "Jaki status ma zamówienie Z/215/2026?",
            "Ile hałasu w decybelach wytwarza piła Dalkon PF-3200?",
            "Czy firma dopłaca do karty sportowej?",
        )
    ),
]
