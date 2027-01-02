"""Seeded bonsai species catalog with twelve-month care calendars.

The data is derived from ``docs/reference/soorten.md`` and
``docs/reference/jaarkalender.md``. Care text is Dutch, code and comments are
English. Calendars are generated from a family baseline plus species-specific
repotting, feeding, wiring and pruning windows so every entry stays consistent
with the master rules (repot windows, stop feeding in October, wiring seasons).
"""

from __future__ import annotations

MONTH_NAMES = [
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
]

FAMILY_LABELS = {
    "conifer": "Coniferen",
    "bladvalder": "Bladvallers",
    "tropisch": "Tropisch / subtropisch",
}

FAMILY_EMOJI = {
    "conifer": "🌲",
    "bladvalder": "🍁",
    "tropisch": "🌴",
}


def task(title: str, detail: str, level: str = "must") -> dict:
    return {"title": title, "detail": detail, "level": level}


# ---------------------------------------------------------------------------
# Family baselines: one or two seasonal jobs for every month. Species-specific
# repotting, pruning, wiring and feeding tasks are appended by build_calendar.
# ---------------------------------------------------------------------------

FAMILY_BASE: dict[str, dict[int, list[dict]]] = {
    "conifer": {
        1: [
            task("Winterrust respecteren", "Geen snoei of verpotting; laat de boom volledig tot rust komen.", "must"),
            task("Kluit controleren op uitdroging", "Bij droge, winderige vorst: water geven zodra de kluit droog aanvoelt.", "can"),
        ],
        2: [
            task("Knoppen controleren", "Controleer of de knoppen nog gesloten zijn; nog niet verpotten of snoeien.", "can"),
            task("Pot en ankers inspecteren", "Controleer ankerdraden en de pot op vorstschade.", "can"),
        ],
        3: [
            task("Knopuitloop volgen", "Zodra de knoppen zwellen is het verpotvenster open; daarna de boom niet meer verstoren.", "must"),
        ],
        4: [
            task("Groei monitoren", "Nieuwe naalden en scheuten volgen; bij late vorst de boom afdekken.", "can"),
            task("Eerste watergift na vorst", "Geef volledig water zodra de grond ontdooid is en de kluit droog aanvoelt.", "must"),
        ],
        5: [
            task("Water en ongedierte checken", "Controleer vochtigheid en kijk onder de naalden naar luizen en spint.", "must"),
        ],
        6: [
            task("Groeispurt begeleiden", "Zachte groei met de pincet aanpakken; geen schaar op verhoute takken.", "must"),
        ],
        7: [
            task("Hitte en schaduw", "Bij temperaturen boven 30 °C de pot in de schaduw zetten en de kluit vochtig houden.", "must"),
        ],
        8: [
            task("Groeispurt afronden", "Laatste groeipunten verwijderen zodat de vorm voor de winter vastligt.", "can"),
        ],
        9: [
            task("Structuursnoei verkennen", "Vanaf de tweede helft van september mogen dode en storende takken weg.", "can"),
        ],
        10: [
            task("Draad en structuur controleren", "Controleer aangebracht draad en verwijder het voordat het in de bast groeit.", "must"),
            task("Mest geven stoppen", "Na de eerste nachtvorst geen mest meer; de boom moet afharden.", "must"),
        ],
        11: [
            task("Vorstbescherming voorbereiden", "Zet de pot op een beschutte plek en bescherm bij strenge vorst.", "must"),
        ],
        12: [
            task("Winterrust", "Weinig water, veel licht en geen mest; controleer de pot op vorstscheuren.", "must"),
        ],
    },
    "bladvalder": {
        1: [
            task("Vorstbescherming controleren", "Zet de pot vorstvrij of bescherm hem tegen langdurige strenge vorst.", "must"),
            task("Dode takken bekijken", "Noteer dode of kruisende takken voor de structuursnoei; nu nog niet zagen.", "can"),
        ],
        2: [
            task("Knoppen controleren", "Controleer de knoppen; snoei nog niet voordat vorstgevaar voorbij is.", "can"),
            task("Vorst afwachten", "Bescherm bij late nachtvorst; het verpotvenster opent in maart.", "must"),
        ],
        3: [
            task("Uitloop volgen", "Zodra de knoppen openbreken niet meer verpotten; bescherm jong blad tegen late vorst.", "must"),
        ],
        4: [
            task("Jong blad beschermen", "Bij late vorst 's nachts afdekken; zorg voor gelijkmatig vocht.", "must"),
        ],
        5: [
            task("Groei bijhouden", "Controleer op bladluis en houd de vorm in het oog tijdens de groeispurt.", "must"),
        ],
        6: [
            task("Vorm controleren", "Kijk welke scheuten te lang worden en welke takken ruimte nodig hebben.", "can"),
        ],
        7: [
            task("Hitte en water", "Extra water bij hitte, maar nooit laten staan in een natte schotel.", "must"),
        ],
        8: [
            task("Tweede groeironde", "Controleer of een tweede knipronde nodig is om de vorm te verfijnen.", "can"),
        ],
        9: [
            task("Bladverkleuring volgen", "Normale herfstverkleuring; verwijder gevallen blad om schimmel te voorkomen.", "can"),
        ],
        10: [
            task("Gevallen blad opruimen", "Ruim blad op en stop met mest; de boom bouwt reserves op.", "must"),
        ],
        11: [
            task("Bladval afronden", "Controleer kale structuur op dode takken; nog geen verpotting.", "can"),
        ],
        12: [
            task("Winterrust", "Geen mest, weinig water en de pot beschermen tegen vorstschade.", "must"),
        ],
    },
    "tropisch": {
        1: [
            task("Rust binnen", "Houd de boom op 10 °C of warmer, met veel licht en weinig water.", "must"),
        ],
        2: [
            task("Licht en luchtvochtigheid", "Controleer of de plek licht genoeg is; niet verpotten in de rustperiode.", "can"),
        ],
        3: [
            task("Groei komt op gang", "Water geven zodra de grond droog aanvoelt; nog geen zware mestgift.", "must"),
        ],
        4: [
            task("Eerste halve mestgift", "Vanaf half april voorzichtig mest geven op vochtig substraat.", "must"),
        ],
        5: [
            task("Groeispurt benutten", "Snoeien en vormen tijdens actieve groei; controleer op spint.", "must"),
        ],
        6: [
            task("Zomerverzorging", "Veel water en mest, maar laat de kluit nooit verzadigd staan.", "must"),
        ],
        7: [
            task("Hitte en luchten", "Ventileer op warme dagen en bescherm tegen felle middagzon.", "must"),
        ],
        8: [
            task("Mest afbouwen", "Bouw de mestgift af richting het najaar.", "can"),
        ],
        9: [
            task("Naar binnen voorbereiden", "Controleer op ongedierte voordat de boom naar de warme kamer gaat.", "must"),
        ],
        10: [
            task("Binnenhalen", "Haal de boom binnen vóór nachten onder 10 °C; stop met mest.", "must"),
        ],
        11: [
            task("Stabiel binnenklimaat", "Vermijd tocht en temperatuurschokken; minder water geven.", "must"),
        ],
        12: [
            task("Rust binnen", "Weinig water, geen mest en zoveel mogelijk licht.", "must"),
        ],
    },
}


def month_window_label(months: list[int]) -> str:
    names = [MONTH_NAMES[m - 1] for m in sorted(months)]
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]}-{names[1]}"
    return ", ".join(names)


def build_calendar(
    family: str,
    repot_months: list[int],
    repot_detail: str,
    feed_months: list[int],
    feed_detail: str,
    wire_months: list[int],
    wire_detail: str,
    prune: dict[int, tuple[str, str, str]],
    extra: dict[int, list[dict]] | None = None,
    avoid: dict[int, list[str]] | None = None,
    repot_level: str = "must",
) -> dict:
    """Combine the family baseline with species-specific windows."""
    extra = extra or {}
    avoid = avoid or {}
    repot_months = sorted(set(repot_months))
    window = month_window_label(repot_months)
    calendar: dict[str, dict] = {}

    for month in range(1, 13):
        items = [dict(item) for item in FAMILY_BASE[family][month]]

        if month in repot_months:
            items.append(task("Verpotten", repot_detail, repot_level))
        if month in feed_months:
            items.append(task("Mest geven", feed_detail, "must"))
        if month in wire_months:
            items.append(task("Draad aanbrengen", wire_detail, "can"))
        if month in prune:
            title, detail, level = prune[month]
            items.append(task(title, detail, level))
        for item in extra.get(month, []):
            items.append(dict(item))

        # De-duplicate by title while keeping insertion order.
        seen: set[str] = set()
        unique: list[dict] = []
        for item in items:
            if item["title"] in seen:
                continue
            seen.add(item["title"])
            unique.append(item)

        month_avoid: list[str] = []
        if month not in repot_months:
            month_avoid.append(f"Verpotten (venster: {window})")
        if month >= 10:
            month_avoid.append("Mest geven (gestopt in oktober)")
        for item in avoid.get(month, []):
            if item not in month_avoid:
                month_avoid.append(item)

        calendar[str(month)] = {"do": unique, "avoid": month_avoid}

    return calendar


def _make(
    slug: str,
    name: str,
    family: str,
    aliases: str,
    summary: str,
    repot_months: list[int],
    repot_detail: str,
    feed_months: list[int],
    feed_detail: str,
    wire_months: list[int],
    wire_detail: str,
    prune: dict[int, tuple[str, str, str]],
    extra: dict[int, list[dict]] | None = None,
    avoid: dict[int, list[str]] | None = None,
    repot_level: str = "must",
) -> dict:
    return {
        "slug": slug,
        "name": name,
        "family": family,
        "aliases": aliases,
        "summary": summary,
        "repot_months": repot_months,
        "calendar": build_calendar(
            family=family,
            repot_months=repot_months,
            repot_detail=repot_detail,
            feed_months=feed_months,
            feed_detail=feed_detail,
            wire_months=wire_months,
            wire_detail=wire_detail,
            prune=prune,
            extra=extra,
            avoid=avoid,
            repot_level=repot_level,
        ),
    }


LIME_FREE = "Gebruik kalkvrij regenwater; kraanwater is te hard voor deze soort."

SPECIES: list[dict] = [
    # ----------------------------------------------------------------- conifers
    _make(
        slug="pinus",
        name="Pinus (den)",
        family="conifer",
        aliases="Pinus, den, witte den, Pinus parviflora",
        summary="Krachtige den met naalden in bosjes; verpot vóór de knopuitloop en werk met knopselectie in juni.",
        repot_months=[3, 4],
        repot_detail="Verpotten vóór de knopuitloop, in grof korrelsubstraat (akadama/pumice). Daarna 4-6 weken geen mest en twee weken schaduw.",
        feed_months=[5, 6, 7, 8, 9],
        feed_detail="Halfdosering meststof, alleen op vochtig substraat; stop in oktober zodat de boom kan afharden.",
        wire_months=[10, 11, 12, 1, 2],
        wire_detail="Draad aanbrengen op de verhoute takken; controleer maandelijks op insnoering.",
        prune={
            6: ("Knopselectie", "Selecteer de knoppen: zwakke en dubbele knoppen weg, sterke knoppen behouden voor een compacte kroon.", "must"),
            7: ("Naaldprikken", "Nieuwe naalden inkorten zodat de vorm compact blijft; niet alle naalden in één keer verwijderen.", "can"),
            9: ("Structuursnoei", "Vanaf de tweede helft van september dode en storende takken verwijderen.", "must"),
            10: ("Structuursnoei afronden", "Rond de structuursnoei af vóór de eerste nachtvorst; grote wonden vermijden.", "can"),
        },
        extra={
            5: [task("Kaarsen controleren", "Verwijder overtollige mannelijke kaarsen voordat ze stuifmeel geven.", "can")],
            10: [task("Winterknoppen beschermen", "Laat de eindknoppen ongemoeid; ze bevatten de groei voor volgend voorjaar.", "can")],
        },
        avoid={
            5: ["Snoeien met de schaar (naalden niet knippen)"],
            6: ["Volledig terugknippen van alle naalden in één keer"],
            7: ["Verpotten (wortels zijn nu actief)"],
            8: ["Verpotten in de hitte"],
        },
    ),
    _make(
        slug="pinus-nigra",
        name="Pinus nigra (zwarte den)",
        family="conifer",
        aliases="Pinus nigra, zwarte den, Oostenrijkse den",
        summary="Robuuste den met donkere, stijve naalden; verdraagt droogte goed en leent zich voor krachtige vormen.",
        repot_months=[3, 4],
        repot_detail="Verpotten vóór de knopuitloop; de fijne kwekersgrond vervangen door grof korrelsubstraat en daarna goed aandrukken.",
        feed_months=[5, 6, 7, 8, 9],
        feed_detail="Halfdosering, bij voorkeur organische meststof; stop in oktober.",
        wire_months=[10, 11, 12, 1, 2],
        wire_detail="Draad in het najaar en de vroege winter; takken zijn stijf, dus in kleine stappen buigen.",
        prune={
            6: ("Kaarsen breken", "Breek de nieuwe kaarsen met de vingers op ongeveer de helft; nooit met een schaar.", "must"),
            9: ("Structuursnoei", "Dode en te zware takken verwijderen; laat de karakteristieke open structuur intact.", "must"),
        },
        extra={
            4: [task("Wortelgroei volgen", "Na het verpotten de eerste weken beschut houden en niet bemesten.", "can")],
            8: [task("Hars controleren", "Verwijder overtollig hars rond wonden en controleer op bastkevers.", "can")],
        },
        avoid={
            5: ["Snoeien met de schaar"],
            7: ["Verpotten tijdens hitte"],
            11: ["Zware structuursnoei vóór de vorst"],
        },
    ),
    _make(
        slug="pinus-sylvestris",
        name="Pinus sylvestris (grove den)",
        family="conifer",
        aliases="Pinus sylvestris, grove den, Scotch pine",
        summary="Snelgroeiende den met karakteristieke oranje schors; vraagt om tijdige knopselectie en een droge, zonnige standplaats.",
        repot_months=[3, 4],
        repot_detail="Verpotten vóór de knopuitloop; wortels voorzichtig losmaken en in ademend substraat zetten.",
        feed_months=[5, 6, 7, 8, 9],
        feed_detail="Halfdosering; niet voeden in de eerste zes weken na het verpotten, stop in oktober.",
        wire_months=[10, 11, 12, 1, 2],
        wire_detail="Draad aanbrengen na de groeispurt; controleer de bast regelmatig, want die is gevoelig voor insnoering.",
        prune={
            5: ("Kaarsen selecteren", "Te lange kaarsen verwijderen voordat ze verhouten.", "can"),
            6: ("Knopselectie", "Kies twee sterke knoppen per punt en verwijder de rest voor fijne vertakking.", "must"),
            9: ("Structuursnoei", "Storende takken verwijderen; de kroon mag open en luchtig blijven.", "must"),
        },
        extra={
            7: [task("Naaldkleur controleren", "Geelgroene naalden kunnen op voedingstekort wijzen; geen extra mest in de hitte.", "can")],
            12: [task("Wintercheck", "Controleer of de pot niet is ingevroren en of de boom niet scheef staat door wind.", "can")],
        },
        avoid={
            6: ["Snoeien met de schaar"],
            7: ["Verpotten in droge hitte"],
            10: ["Mest geven na de eerste nachtvorst"],
        },
    ),
    _make(
        slug="juniperus",
        name="Juniperus (jeneverbes)",
        family="conifer",
        aliases="Juniperus, jeneverbes, Juniperus chinensis, Juniperus procumbens",
        summary="Veerkrachtige conifeer met schubben; nooit met de schaar op verhoute takken, altijd met de pincet.",
        repot_months=[3, 4],
        repot_detail="Verpotten in maart-april; de kluit goed doorworteld laten en in grof substraat zetten.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Halfdosering; tussen de gietbeurten mag de kluit goed opdrogen.",
        wire_months=[1, 2, 3, 10, 11, 12],
        wire_detail="Draad jaarrond mogelijk, maar niet bij strenge vorst; verwijder het binnen zes maanden.",
        prune={
            5: ("Pincet onderhoud", "Zachte groene groei met de pincet terugknippen; verhoute takken niet met de schaar aanraken.", "must"),
            6: ("Groeispurt intomen", "Te lange scheuten met de pincet verwijderen en de vorm bewaken.", "must"),
            7: ("Pincet onderhoud", "Blijf zacht groen bijknippen; laat geen kale plekken ontstaan.", "can"),
            9: ("Structuursnoei", "Dode takken en ongewenste vertakkingen verwijderen.", "must"),
        },
        extra={
            4: [task("Bast controleren", "Controleer op zonnebrand en verwijder beschadigde schors niet te agressief.", "can")],
            10: [task("Draad controleren", "Controleer alle draad op insnoering voordat de boom in rust gaat.", "must")],
        },
        avoid={
            m: ["Schaar op verhoute takken (altijd met de pincet)"] for m in range(1, 13)
        }
        | {
            7: ["Schaar op verhoute takken (altijd met de pincet)", "De kluit lang nat laten staan"],
            12: ["Schaar op verhoute takken (altijd met de pincet)", "Draad aanbrengen bij strenge vorst"],
        },
    ),
    _make(
        slug="picea",
        name="Picea (spar)",
        family="conifer",
        aliases="Picea, spar, fijnspar, Picea abies, Picea glauca",
        summary="Fijne spar met gevoelige wortels; vroeg verpotten en daarna schaduw geven, matig bemesten.",
        repot_months=[2, 3],
        repot_detail="Vroeg verpotten (februari-maart) vóór de knopuitloop; wortels zijn gevoelig, dus zo min mogelijk verstoren.",
        feed_months=[5, 6, 7, 8],
        feed_detail="Gematigd bemesten; te veel voeding geeft losse, slappe groei. Stop in oktober.",
        wire_months=[2, 3, 10, 11],
        wire_detail="Draad in het vroege voorjaar of najaar; fijne takken voorzichtig buigen.",
        prune={
            5: ("Pincet onderhoud", "Nieuwe scheuten met de pincet inkorten; niet in één keer kaal knippen.", "must"),
            6: ("Vormsnoei", "Te lange scheuten terugknippen en de fijne vertakking behouden.", "can"),
            9: ("Structuursnoei", "Dode takken verwijderen; laat de natuurlijke kegelvorm intact.", "must"),
        },
        extra={
            4: [task("Schaduw na verpotting", "Houd de boom twee weken in de schaduw en windvrij na het verpotten.", "must")],
            7: [task("Spint controleren", "Controleer de onderkant van de naalden op spint bij warm, droog weer.", "can")],
        },
        avoid={
            4: ["Verpotten na de knopuitloop"],
            7: ["Felle middagzon op een vers verpotte boom"],
            8: ["Sterke mestgift"],
        },
    ),
    _make(
        slug="larix",
        name="Larix (lariks)",
        family="conifer",
        aliases="Larix, lariks, Larix decidua, Larix kaempferi",
        summary="Bladverliezende conifeer; de gele naaldval in het najaar is normaal. Snoei in de winter, mest in de zomer.",
        repot_months=[3],
        repot_detail="Verpotten in maart vóór de naalden uitlopen; daarna goed water geven en beschut houden.",
        feed_months=[5, 6, 7],
        feed_detail="Mest in de zomer, halfdosering; stop in oktober.",
        wire_months=[1, 2, 3, 11, 12],
        wire_detail="Draad in de winter op de kale takken; controleer in het voorjaar op insnoering.",
        prune={
            6: ("Zomersnoei", "Te lange scheuten inkorten; lariks verdraagt snoei in het groeiseizoen goed.", "can"),
            12: ("Wintersnoei", "Structuur en dode takken aanpakken nu de boom kaal is.", "must"),
        },
        extra={
            4: [task("Naalduitloop volgen", "De eerste groene naalden verschijnen; bescherm tegen late vorst.", "can")],
            10: [task("Naaldval accepteren", "Geel-oranje naalden en naaldval zijn normaal; ruim gevallen naalden op.", "must")],
        },
        avoid={
            10: ["Naaldval als ziekte behandelen"],
            11: ["Verpotten (buiten het voorjaarsvenster)"],
            7: ["Mest geven in de piekhitte"],
        },
    ),
    _make(
        slug="taxus",
        name="Taxus",
        family="conifer",
        aliases="Taxus, taxus, Taxus baccata, venijnboom",
        summary="Donkergroene, fijn vertakte conifeer; snoeit goed, maar alle delen zijn giftig. Verpot maart-mei.",
        repot_months=[3, 4, 5],
        repot_detail="Verpotten in maart-mei; taxus verdraagt dit ruim venster goed, mits de kluit vochtig blijft.",
        feed_months=[5, 6, 7, 8],
        feed_detail="Halfdosering in het groeiseizoen; stop in oktober.",
        wire_months=[3, 4, 5, 10, 11],
        wire_detail="Draad op de jonge takken; de bast is taai maar controleer toch elke maand.",
        prune={
            6: ("Groeispurt snoeien", "De groeispurt met de pincet of snoeischaar in vorm brengen; taxus loopt goed uit.", "must"),
            9: ("Vormsnoei", "Lichte vormsnoei en dode takken verwijderen.", "can"),
        },
        extra={
            7: [task("Water geven", "Taxus houdt van gelijkmatig vocht; laat de kluit niet uitdrogen in de zomer.", "must")],
            11: [task("Giftigheid melden", "Alle delen zijn giftig; houd snoeiafval buiten bereik van kinderen en huisdieren.", "can")],
        },
        avoid={
            7: ["De kluit volledig laten uitdrogen"],
            12: ["Snoeien bij strenge vorst"],
        },
    ),
    # -------------------------------------------------------------- deciduous
    _make(
        slug="acer-palmatum",
        name="Acer palmatum (esdoorn)",
        family="bladvalder",
        aliases="Acer, esdoorn, Acer palmatum, Japanse esdoorn",
        summary="Japanse esdoorn met fijn blad; verpot vóór uitloop, knip in mei-juni op 1-2 knop en beschut tegen middagzon.",
        repot_months=[3],
        repot_detail="Verpotten in maart vóór de uitloop, in vochtig korrelsubstraat; daarna twee weken schaduw en geen mest.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Meststof met weinig stikstof, halfdosering; stop in oktober.",
        wire_months=[11, 12, 1, 2],
        wire_detail="Draad op de kale takken in de winter; de bast is dun, dus bescherm dikke takken met raffia.",
        prune={
            5: ("Knippen op 1-2 knop", "Jonge scheuten terugknippen op één of twee knopen voor fijne vertakking.", "must"),
            6: ("Zomerknippen", "Te lange scheuten inkorten; niet te veel blad in één keer wegnemen.", "must"),
            12: ("Structuursnoei", "Structuursnoei in de winterkaal; dode en kruisende takken verwijderen.", "can"),
            1: ("Structuursnoei afronden", "Rond de wintersnoei af vóór de knoppen zwellen.", "can"),
        },
        extra={
            4: [task("Late vorst beschermen", "Jong blad is vorstgevoelig; dek af bij nachtvorst.", "must")],
            7: [task("Middagzon weren", "Zet de boom uit de felle middagzon om bladverbranding te voorkomen.", "must")],
            10: [task("Windbeschutting", "Beschut de boom tegen herfstwind; bladverlies is nu normaal.", "can")],
        },
        avoid={
            6: ["Mest met veel stikstof"],
            7: ["Felle middagzon en droogte"],
            8: ["Blad verbranden door water op hete bladeren"],
            11: ["Verpotten in het najaar"],
        },
    ),
    _make(
        slug="fagus-carpinus",
        name="Fagus / Carpinus (beuk / haagbeuk)",
        family="bladvalder",
        aliases="Fagus, beuk, Carpinus, haagbeuk, Fagus sylvatica, Carpinus betulus",
        summary="Beuk en haagbeuk lijken op elkaar en vragen dezelfde verzorging: verpot in maart en knip twee keer per seizoen.",
        repot_months=[3],
        repot_detail="Verpotten in maart vóór de uitloop; de fijne wortels niet laten uitdrogen.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Mest in het groeiseizoen, halfdosering; stop in oktober.",
        wire_months=[11, 12, 1, 2],
        wire_detail="Draad in de winter op de kale takken; niet te strak om jonge scheuten.",
        prune={
            6: ("Eerste knipronde", "Jonge scheuten terugknippen op de gewenste vorm; beuk en haagbeuk lopen goed uit.", "must"),
            8: ("Tweede knipronde", "Tweede knip voor een fijne vertakking en een strakke silhouetlijn.", "must"),
            2: ("Structuursnoei", "Dode en kruisende takken verwijderen vóór de uitloop.", "can"),
        },
        extra={
            7: [task("Middagschaduw bij hitte", "Haagbeuk en beuk kunnen bij extreme hitte blad verbranden; geef schaduw.", "can")],
            10: [task("Bladopruiming", "Verwijder gevallen blad om schimmels in het substraat te beperken.", "must")],
        },
        avoid={
            6: ["Te drastisch terugsnoeien in één keer"],
            9: ["Mest geven na september"],
            11: ["Verpotten in de herfst"],
        },
    ),
    _make(
        slug="ulmus-zelkova",
        name="Ulmus / Zelkova (iep)",
        family="bladvalder",
        aliases="Ulmus, iep, Zelkova, Zelkova serrata, Chinese iep",
        summary="Sterk vertakkende iep; knip bij 4-6 blad, draad in najaar/winter en accepteer de normale bladval in oktober-november.",
        repot_months=[3, 4],
        repot_detail="Verpotten in maart-april vóór of tijdens de vroege uitloop; daarna goed water geven.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Halfdosering; iep groeit snel, dus voeding en water gelijkmatig houden. Stop in oktober.",
        wire_months=[10, 11, 12, 1],
        wire_detail="Draad in het najaar en de winter; controleer omdat iep snel dikker wordt.",
        prune={
            5: ("Knippen bij 4-6 blad", "Scheuten terugknippen zodra ze vier tot zes bladeren hebben.", "must"),
            8: ("Tweede knip", "Tweede groeironde intomen en de vorm strak houden.", "must"),
            2: ("Structuursnoei", "Dode en kruisende takken verwijderen vóór de uitloop.", "can"),
        },
        extra={
            6: [task("Bladluis controleren", "Iep is gevoelig voor bladluis; grijp vroeg in met water of zeep.", "can")],
            11: [task("Bladval accepteren", "Bladval in oktober-november is normaal; geen noodmaatregelen nemen.", "must")],
        },
        avoid={
            7: ["De kluit laten uitdrogen"],
            10: ["Bladval als probleem behandelen"],
            12: ["Draad vergeten te controleren"],
        },
    ),
    _make(
        slug="pyracantha",
        name="Pyracantha (vuurdorn)",
        family="bladvalder",
        aliases="Pyracantha, vuurdorn, Pyracantha coccinea",
        summary="Wintergroene bladvaller met witte bloei in juni en rode bessen in het najaar; snoei na de bloei.",
        repot_months=[3],
        repot_detail="Verpotten in maart vóór de uitloop; draag handschoenen vanwege de doorns.",
        feed_months=[4, 5, 6, 7, 8],
        feed_detail="Mest in het groeiseizoen; in de vruchtfase minder stikstof. Stop in oktober.",
        wire_months=[11, 12, 1, 2],
        wire_detail="Draad in de winter; bescherm de bast en let op de doorns.",
        prune={
            6: ("Snoei na de bloei", "Na de bloei de uitgebloeide takken terugknippen; dat geeft ruimte voor nieuwe bloei.", "must"),
            9: ("Vormsnoei", "Lichte vormsnoei en te lange scheuten inkorten; bessen zoveel mogelijk sparen.", "can"),
            2: ("Structuursnoei", "Dode en kruisende takken verwijderen vóór de uitloop.", "can"),
        },
        extra={
            7: [task("Vruchtzetting volgen", "Laat de bessen rijpen; niet te veel water geven rond de bloei.", "can")],
            11: [task("Bessen laten zitten", "De bessen zijn wintervoedsel voor vogels en sieren de kale takken.", "can")],
        },
        avoid={
            6: ["Snoeien tijdens de bloei"],
            7: ["De kluit nat laten staan"],
            12: ["Zwaar snoeien in de vorst"],
        },
    ),
    _make(
        slug="prunus-mume",
        name="Prunus mume (Japanse abrikoos)",
        family="bladvalder",
        aliases="Prunus mume, Japanse abrikoos, mume, abrikoos",
        summary="Bloeit in februari-maart op de kale takken; verpot en snoei na de bloei en mest daarna.",
        repot_months=[3],
        repot_detail="Verpotten na de bloei in maart; voorzichtig met de wortels en daarna beschut houden.",
        feed_months=[4, 5, 6, 7, 8],
        feed_detail="Mest na de bloei, halfdosering; stop in oktober.",
        wire_months=[5, 6, 7],
        wire_detail="Draad na de bloei tijdens de groei; controleer regelmatig op insnoering.",
        prune={
            3: ("Vormsnoei na bloei", "Snoei direct na de bloei; dan zijn de knoppen voor volgend jaar nog niet aangelegd.", "must"),
            6: ("Zomersnoei", "Te lange scheuten inkorten en de vorm verfijnen.", "can"),
        },
        extra={
            2: [task("Bloeitakken sparen", "Laat de bloeitakken ongemoeid; snoei pas na de bloei.", "must")],
            4: [task("Vruchtvorming", "Verwijdereventueel jonge vruchten als de boom te veel energie steekt in vruchtzetting.", "can")],
        },
        avoid={
            1: ["Snoeien tijdens de bloei"],
            2: ["Snoeien tijdens de bloei"],
            10: ["Mest geven in het najaar"],
            12: ["Verpotten in de winter"],
        },
    ),
    _make(
        slug="prunus-mahaleb",
        name="Prunus mahaleb (weichsel)",
        family="bladvalder",
        aliases="Prunus mahaleb, weichsel, steenkers, mahaleb",
        summary="Weichsel met gladde bast; nooit structuursnoei in najaar of winter vanwege zilverziekte en bacteriekanker.",
        repot_months=[3],
        repot_detail="Verpotten in maart vóór de uitloop; daarna twee weken beschut en geen mest.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Mest in het voorjaar en de zomer (0-10-10 in het najaar tot half oktober), daarna stoppen.",
        wire_months=[10, 11, 12, 1, 2],
        wire_detail="Draad in het najaar en de winter; de bast is glad en gevoelig, controleer vanaf vier maanden.",
        prune={
            4: ("Vormsnoei na bloei", "Vormsnoei direct na de bloei (april-mei), wanneer de sapstroom op gang is.", "must"),
            5: ("Vormsnoei afronden", "Rond de vormsnoei af; kleine wonden direct dichten met cut paste.", "must"),
            6: ("Dikke sneden behandelen", "Dikke takken vroeg in de zomer zagen en de wonden met cut paste dichten.", "can"),
        },
        extra={
            7: [task("Zilverziekte controleren", "Let op zilverkleurig blad en donkere takken; verwijder verdachte takken direct.", "must")],
            11: [task("Bast beschermen", "Geen snoei; bescherm de gladde bast tegen vorst en mechanische schade.", "must")],
        },
        avoid={
            m: ["Structuursnoei (zilverziekte/bacteriekanker)"] for m in (9, 10, 11, 12, 1, 2)
        }
        | {
            4: ["Snoeiwonden ongedicht laten"],
            5: ["Snoeiwonden ongedicht laten"],
            6: ["Snoeien in nat, koud weer"],
            7: ["Grote wonden maken zonder cut paste"],
        },
    ),
    # ---------------------------------------------------------------- tropical
    _make(
        slug="ficus",
        name="Ficus",
        family="tropisch",
        aliases="Ficus, ficus, Ficus retusa, Ficus microcarpa, Ficus benjamina",
        summary="Sterke kamerbonsai met latex; snoei jaarrond, verpot in juni en verwijder draad binnen drie maanden.",
        repot_months=[6],
        repot_detail="Verpotten in juni (binnenhuis ook maart-mei); daarna warm en tochtvrij houden.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Maandelijks halfdosering in het groeiseizoen; stop in oktober.",
        wire_months=[1, 2, 3, 4, 5, 9, 10, 11, 12],
        wire_detail="Draad jaarrond mogelijk, maar verwijder het binnen drie maanden; de bast is zacht en littekent snel.",
        prune={
            2: ("Snoei in de rust", "Lichte snoei binnen is mogelijk; laat de latex eerst drogen.", "can"),
            5: ("Snoeien in de groei", "Te lange scheuten inkorten; de latex stopt pas na enkele minuten, dus niet direct afvegen.", "must"),
            9: ("Vormsnoei", "Vorm verfijnen voor de winter; niet te veel blad in één keer wegnemen.", "must"),
        },
        extra={
            3: [task("Tocht vermijden", "Ficus reageert op tocht met bladval; houd de plek stabiel.", "must")],
            7: [task("Bladval controleren", "Bladval door verplaatsing of tocht is normaal; herstel de stabiele plek.", "can")],
            11: [task("Licht bijgeven", "Zet de boom op de lichtste plek; aanvullende lamp kan in de winter helpen.", "can")],
        },
        avoid={
            1: ["Verpotten in de rustperiode"],
            2: ["Koude tocht en temperatuurschokken"],
            7: ["De kluit in water laten staan"],
            12: ["Snoeien en direct in een koude ruimte zetten"],
        },
    ),
    _make(
        slug="portulacaria-crassula",
        name="Portulacaria / Crassula (jade)",
        family="tropisch",
        aliases="Portulacaria, Crassula, jade, jadeplant, olifantenstruik",
        summary="Vetplant-bonsai die droogte verdraagt; weinig water in de winter en draad slechts één tot twee maanden laten zitten.",
        repot_months=[3, 4, 5, 6],
        repot_detail="Verpotten in maart-juni in zeer goed drainerend substraat; daarna enkele dagen niet water geven.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Weinig mest, halfdosering; in de winter helemaal niet.",
        wire_months=[1, 2, 3, 4, 5, 9, 10, 11, 12],
        wire_detail="Draad kort laten zitten (1-2 maanden); de takken zijn zacht en beschadigen snel.",
        prune={
            5: ("Knippen in de groei", "Scheuten continu inkorten; jade verdraagt stevig snoeien.", "must"),
            6: ("Vorm behouden", "Te lange scheuten terugknippen en de vertakking stimuleren.", "must"),
            7: ("Knippen", "Blijf knippen tijdens de groeispurt; niet te veel blad wegnemen.", "can"),
            8: ("Knippen", "Laatste knipronde voor de winter; daarna rustiger aan.", "can"),
        },
        extra={
            4: [task("Water geven", "Water pas als het substraat volledig droog is; jade is gevoelig voor wortelrot.", "must")],
            11: [task("Droog houden", "Geef in de winter nauwelijks water; houd de grond bijna droog.", "must")],
        },
        avoid={
            7: ["Veel water geven in de hitte"],
            8: ["De kluit nat laten staan"],
            11: ["Water geven op een koude kluit"],
            12: ["Mest geven"],
        },
    ),
    _make(
        slug="serissa",
        name="Serissa (sneeuwroosje)",
        family="tropisch",
        aliases="Serissa, sneeuwroosje, Serissa foetida",
        summary="Fijnbloemig kamerboompje dat stressgevoelig is: kalkvrij water, 15-25 °C en niet steeds verplaatsen.",
        repot_months=[6],
        repot_detail="Verpotten in juni in licht zuur, goed drainerend substraat; daarna weinig verstoren.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Halfdosering in het groeiseizoen; stop in oktober.",
        wire_months=[3, 4, 5, 9, 10],
        wire_detail="Draad voorzichtig op jonge takken; controleer elke maand, de bast is zeer dun.",
        prune={
            6: ("Knippen na bloei", "Uitgebloeide scheuten terugknippen; serissa bloeit op jong hout.", "must"),
            7: ("Vorm behouden", "Te lange scheuten inkorten en de fijne vertakking stimuleren.", "can"),
        },
        extra={
            2: [task("Stabiele plek", "Verplaats de plant niet onnodig; stres geeft bladval.", "must")],
            7: [task("Kalkvrij water", LIME_FREE, "must")],
            11: [task("Luchtvochtigheid", "Houd de luchtvochtigheid op peil bij verwarming; geen natte bladeren 's nachts.", "can")],
        },
        avoid={
            m: ["Kalkhoudend water"] for m in range(1, 13)
        }
        | {
            1: ["Verplaatsen of tocht"],
            7: ["De kluit laten uitdrogen"],
            12: ["Koude tocht en natte voeten"],
        },
    ),
    _make(
        slug="carmona",
        name="Carmona (theeboompje)",
        family="tropisch",
        aliases="Carmona, theeboompje, Carmona retusa, Fukien tea",
        summary="Fijnbladig kamerbonsai uit de tropen; houd hem het hele jaar boven 15 °C en geef kalkvrij water.",
        repot_months=[6],
        repot_detail="Verpotten in juni in goed drainerend substraat; daarna warm en beschut houden.",
        feed_months=[4, 5, 6, 7, 8, 9],
        feed_detail="Halfdosering in het groeiseizoen; stop in oktober.",
        wire_months=[3, 4, 5, 9, 10],
        wire_detail="Draad op jonge takken; controleer maandelijks en verwijder op tijd.",
        prune={
            6: ("Knippen na bloei", "Te lange scheuten inkorten; Carmona bloeit graag op jong hout.", "must"),
            7: ("Vormsnoei", "Vorm bijwerken en uitgebloeide bloemen verwijderen.", "can"),
        },
        extra={
            1: [task("Warm houden", "Houd de temperatuur boven 15 °C; koude vensterbanken vermijden.", "must")],
            7: [task("Kalkvrij water", LIME_FREE, "must")],
            10: [task("Spint controleren", "Controleer bij droge binnenlucht op spint.", "can")],
        },
        avoid={
            m: ["Kalkhoudend water"] for m in range(1, 13)
        }
        | {
            1: ["Kouder dan 15 °C"],
            2: ["Tocht en koude lucht"],
            12: ["Verpotten in de rustperiode"],
        },
    ),
    _make(
        slug="olea",
        name="Olea (olijf)",
        family="tropisch",
        aliases="Olea, olijf, olijfboom, Olea europaea",
        summary="Mediterrane olijf; verpot in maart-april, houd hem droog en laat hem koel maar helder overwinteren (5-12 °C).",
        repot_months=[3, 4],
        repot_detail="Verpotten in maart-april in zeer goed drainerend substraat; olijf verdraagt droogte beter dan natte voeten.",
        feed_months=[4, 5, 6, 7, 8],
        feed_detail="Halfdosering in het groeiseizoen; stop in oktober.",
        wire_months=[3, 4, 10, 11],
        wire_detail="Draad in het voorjaar of najaar; de bast is taai maar controleer op insnoering.",
        prune={
            4: ("Vormsnoei", "Vorm en dode takken aanpakken na de winter; olijf loopt krachtig uit.", "must"),
            5: ("Dunnen", "Te dichte groei uitdunnen zodat licht in de kroon komt.", "can"),
            9: ("Vormsnoei", "Lichte vormsnoei na de zomer; niet te veel wegnemen voor de winter.", "can"),
        },
        extra={
            1: [task("Koel overwinteren", "Zet de olijf koel (5-12 °C) en helder; vorstvrij houden.", "must")],
            7: [task("Droogte verdragen", "Laat de kluit tussen gietbeurten opdrogen; niet nat houden.", "must")],
            12: [task("Vorstvrij", "Bescherm tegen vorst; de pot mag niet bevriezen.", "must")],
        },
        avoid={
            1: ["Nat houden van de kluit in de winter"],
            2: ["Warm en donker overwinteren"],
            8: ["De kluit nat laten staan"],
            11: ["Verpotten in het najaar"],
        },
    ),
    _make(
        slug="azalea",
        name="Azalea (Satsuki / Kurume)",
        family="tropisch",
        aliases="Azalea, azalea, Rhododendron, Satsuki, Kurume",
        summary="Bloeit rijk in mei-juni; verpot na de bloei in kanuma, geef kalkvrij water en haal uitgebloeide resten met de pincet weg.",
        repot_months=[3, 4, 5],
        repot_detail="Verpotten na de bloei (maart-mei) in kanuma-substraat; de fijne wortels niet laten uitdrogen.",
        feed_months=[3, 4, 5, 6],
        feed_detail="Mest vóór en na de bloei met een P-K-rijke meststof; halfdosering en stop in oktober.",
        wire_months=[5, 6, 7],
        wire_detail="Draad na de bloei op jonge takken; azalea-bast is dun, controleer elke maand.",
        prune={
            5: ("Uitgebloeide resten", "Uitgebloeide bloemen en zaadresten met de pincet verwijderen; niet aan de knoppen trekken.", "must"),
            6: ("Vormsnoei", "Na de bloei te lange scheuten inkorten en de vorm verfijnen.", "must"),
            9: ("Lichte vormsnoei", "Alleen lichte correctie; de knoppen voor volgend jaar worden nu aangelegd.", "can"),
        },
        extra={
            2: [task("Knoppen beschermen", "Bescherm de bloemknoppen tegen vorst en uitdroging.", "can")],
            7: [task("Kalkvrij water", LIME_FREE, "must")],
            8: [task("Substraat zuur houden", "Gebruik kanuma of zuur substraat; geen kalkhoudende grond.", "can")],
            11: [task("Regenwater", LIME_FREE, "can")],
        },
        avoid={
            m: ["Kalkhoudend water"] for m in range(1, 13)
        }
        | {
            6: ["Mest met veel stikstof"],
            7: ["De kluit laten uitdrogen"],
            10: ["Verpotten na de bloei (venster gesloten)"],
            12: ["Snoeien in de vorst"],
        },
    ),
    _make(
        slug="camellia",
        name="Camellia",
        family="tropisch",
        aliases="Camellia, camellia, Camellia japonica, Camellia sasanqua",
        summary="Wintergroene bloeier met zuur substraat; verpot na de bloei en geef regenwater in plaats van hard kraanwater.",
        repot_months=[3, 4, 5],
        repot_detail="Verpotten na de bloei in zuur, goed drainerend substraat; de fijne wortels niet beschadigen.",
        feed_months=[4, 5, 6, 7],
        feed_detail="Mest na de bloei met een zachte, zure meststof; halfdosering en stop in oktober.",
        wire_months=[4, 5, 6],
        wire_detail="Draad na de bloei op jonge takken; niet te strak vanwege de dunne bast.",
        prune={
            4: ("Snoei na bloei", "Uitgebloeide takken en overtollige scheuten inkorten direct na de bloei.", "must"),
            5: ("Vorm behouden", "Lichte vormsnoei; knoppen voor volgend seizoen sparen.", "can"),
            9: ("Lichte correctie", "Alleen dode en kruisende takken verwijderen.", "can"),
        },
        extra={
            1: [task("Bloei beschermen", "Bescherm de bloemknoppen tegen vorst en felle zon.", "can")],
            7: [task("Kalkvrij water", LIME_FREE, "must")],
            10: [task("Zuur substraat", "Controleer de pH; gebruik regenwater en zuur substraat.", "can")],
        },
        avoid={
            m: ["Kalkhoudend water"] for m in range(1, 13)
        }
        | {
            6: ["Mest met veel stikstof"],
            8: ["De kluit laten uitdrogen"],
            11: ["Verpotten in het najaar"],
            12: ["Snoeien in de vorst"],
        },
    ),
]

SPECIES_BY_SLUG: dict[str, dict] = {entry["slug"]: entry for entry in SPECIES}

# Repotting windows are used by the tree-detail warnings.
REPOT_BY_SLUG: dict[str, list[int]] = {entry["slug"]: list(entry["repot_months"]) for entry in SPECIES}


def get_month(calendar: dict, month: int) -> dict:
    """Return the entry for ``month`` (1-12) from a calendar dict."""
    return calendar.get(str(month), {"do": [], "avoid": []})


def all_months() -> list[tuple[int, str]]:
    return list(enumerate(MONTH_NAMES, start=1))
