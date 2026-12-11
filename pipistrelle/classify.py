"""Reconnaît un « vrai » produit Raspberry Pi (carte seule) à partir de son titre.

Exclut kits, boîtiers, refroidisseurs, câbles, HAT, accessoires tiers « pour Pi 5 », etc.
Renvoie un code produit : PI5 PI500 PI4 PI400 PI3 PI2 PIZERO2 PIZERO CM5 CM4 CM3 PICO, ou None.
"""
from __future__ import annotations

import re
from typing import Optional

_EXCLUDE = re.compile(
    r"\b(kits?|starter|bundle|pack|lot de|cases?|bo[iî]tiers?|coques?|enclosures?|bumper|"
    r"coolers?|cooling|heat ?sinks?|fans?|ventilat\w*|dissipat\w*|hats?|power|alimentation|supply|"
    r"adapt(?:er|ateur)s?|cables?|câbles?|displays?|[ée]crans?|screens?|cam[eé]ras?|ssd|nvme|"
    r"sd ?cards?|micro ?sd|batter(?:y|ie)|jig|io ?board|dev ?kit|breakout|stands?|mounts?|"
    r"stickers?|books?|livres?|probe|programmer|rtc|poe|pcie|m\.2|expansion|shield|breadboard|"
    r"antenn\w*|usb|hdmi|charger|chargeur|incl|inkl|included|platform|"
    r"get started|micropython|touch|connect|guide|magazine|unit only kit|geh[äa]use|netzteil|k[üu]hler|l[üu]fter|kabel|\w*sets?|zubeh[öo]r|konfigurator)\b",
    re.I,
)
# « Waveshare ... for Raspberry Pi 5 », « compatible Pi 4 », etc. : produit tiers
_THIRD_PARTY = re.compile(r"\b(for|pour|compatible|compatibles|für|voor|para)\b", re.I)

_MODELS = [
    ("PI500", r"\bpi\s*500(?!\d)"),
    ("PI400", r"\bpi\s*400(?!\d)"),
    ("CM5", r"(?:compute module|\bcm)\s*5(?!\d)|\bcm5\d{6}\b"),
    ("CM4", r"(?:compute module|\bcm)\s*4(?!\d)|\bcm4\d{6}\b"),
    ("CM3", r"(?:compute module|\bcm)\s*3(?!\d)"),
    ("PICO", r"(?:raspberry|\brpi)\s*(?:pi\s*)?pico\b"),
    ("PIZERO2", r"\bzero\s*2\b"),
    ("PIZERO", r"\bpi\s*zero\b|\bzero\s*(?:w|wh|h)\b"),
    ("PI5", r"\bpi\s*(?:mod[eè]le?\s*)?5(?!\d)"),
    ("PI4", r"\bpi\s*(?:mod[eè]le?\s*)?4(?!\d)"),
    ("PI3", r"\bpi\s*(?:mod[eè]le?\s*)?3(?!\d)"),
    ("PI2", r"\bpi\s*(?:mod[eè]le?\s*)?2(?!\d)"),
]
_CONTEXT = re.compile(r"raspberry|\brpi\b|\bpi\s*(?:\d|zero)|compute module|\bcm\s*\d", re.I)

CODES = [c for c, _ in _MODELS]


def is_accessory(text: str) -> bool:
    """Vrai si le libellé (ex. titre d'une variante) désigne un kit ou un accessoire."""
    return bool(_EXCLUDE.search(text or ""))


def classify(title: str) -> Optional[str]:
    t = " ".join((title or "").replace("®", " ").replace("™", " ").split())
    if not t or _EXCLUDE.search(t) or _THIRD_PARTY.search(t) or not _CONTEXT.search(t):
        return None
    low = t.lower()
    for code, pat in _MODELS:
        if re.search(pat, low):
            return code
    return None


# ------------------------------------------------------------------ catalogue en base (règle de la maquette)
from dataclasses import dataclass  # noqa: E402
import json as _json  # noqa: E402

_LETTRE = "a-zà-ÿœæ"


@dataclass
class Verdict:
    """Résultat du classement d'un titre : modèle reconnu, mot d'exclusion trouvé, ou ni l'un ni l'autre."""
    code: Optional[str] = None
    exclu: Optional[str] = None
    mot: Optional[str] = None       # mot-clé qui a gagné
    accueil: bool = False           # écarté parce que la carte n'est citée que comme carte d'accueil (« … for Pi 5 »)

    @property
    def etat(self) -> str:
        """« x » = écarté (kit, accessoire), « ? » = à classer, sinon le code du modèle."""
        return "x" if self.exclu else (self.code or "?")


_UNE_LETTRE = re.compile(rf"[{_LETTRE}]")
_MOT = re.compile(rf"[{_LETTRE}]+")
# Mots qui prolongent à tort la dernière lettre d'un mot-clé : « Pico w|ithout Headers » n'est pas un Pico W. Les
# suffixes de modèle (« WH », « WHC », « Wifi », « Wireless ») restent acceptés : ils désignent bien la même carte.
_FAUX_PROLONGEMENTS = {"with", "without", "within"}


def trouver(t: str, kw: str) -> int:
    """Position du mot-clé kw dans le titre normalisé t, -1 si absent. Le mot-clé ne commence pas au milieu d'un
    mot (« uno q » n'est pas dans « ventuno q », « pi zero » pas dans « grovepi zero ») et sa dernière lettre ne
    s'allonge pas en « with » / « without » (11/12/2026 : des Pico sans connecteurs rangés en Pico W). Un chiffre ne
    se colle pas à un autre chiffre : « pi 4 » n'est pas dans « pi 40 pin » (une nappe GPIO rangée en Pi 4)."""
    debut, fin = bool(_UNE_LETTRE.match(kw[:1])), bool(_UNE_LETTRE.match(kw[-1:]))
    # début des lettres qui finissent le mot-clé (« w » de « pico w », « b » de « pi 4b ») : c'est ce mot-là, prolongé
    # dans le titre, qui ne doit pas devenir « with » / « without »
    queue = re.search(rf"[{_LETTRE}]+$", kw)
    dernier = queue.start() if queue else len(kw)
    i = t.find(kw)
    while i >= 0:
        avant, apres = t[i - 1:i], t[i + len(kw):i + len(kw) + 1]
        colle_avant = (debut and _UNE_LETTRE.match(avant)) or (kw[:1].isdigit() and avant.isdigit())
        mot = _MOT.match(t, i + dernier) if fin else None
        prolonge = (fin and _UNE_LETTRE.match(apres) and mot is not None and mot.group() in _FAUX_PROLONGEMENTS) \
            or (kw[-1:].isdigit() and apres.isdigit())
        if not colle_avant and not prolonge:
            return i
        i = t.find(kw, i + 1)
    return -1


def normaliser(texte: str) -> str:
    t = (texte or "").replace("®", " ").replace("™", " ")
    t = re.sub(r"[‐-―−]", "-", t)
    t = re.sub(r"\s+-+\s+", " ", t)          # « Thing Plus - ESP32 » se lit comme « Thing Plus ESP32 »
    t = " ".join(t.lower().split())
    # « Modell A+ » (allemand), « Modèle B » (français), « Modelo B » : le mot-clé dit « model »
    return re.sub(r"(?<![a-zà-ÿ])(?:modell|mod[eè]le|modelo)(?![a-zà-ÿ])", "model", t)


# « Developer Kit », « Development Kit », « DevKit » : c'est la carte elle-même (Jetson, ESP32, M5Stack…),
# pas un lot ; ces mots ne déclenchent pas l'exclusion « kit ». De même « Compute Module » (Jetson, LattePanda Mu,
# Banana Pi CM4, SOPine) ne déclenche pas une exclusion « module » ajoutée pour les modules d'extension, et
# « Low Power » (une qualité du processeur) ne déclenche pas « power ».
_KIT_CARTE = re.compile(r"\b(?:(?:development|developer|dev|evaluation|eval)[ -]?kits?|comput(?:e|er)[ -]modules?"
                        r"|(?:ultra[ -])?low[ -]power)\b")

# Mots qui annoncent la carte d'accueil d'un accessoire : « carrier board for Jetson Orin », « boîtier pour Pi 5 ».
# Un nom de carte placé après l'un d'eux n'est pas le produit vendu (1.9.0). En japonais, « 用 » suit le nom.
POUR = ("for", "pour", "für", "voor", "para", "per", "pentru", "för", "dla", "do", "compatible", "compatibles",
        "compatibil", "compatibilă", "compatibile", "kompatibel")
_POUR = re.compile(rf"(?:^|[^{_LETTRE}])({'|'.join(POUR)})(?:[^{_LETTRE}]|$)")
# Mots d'exclusion qui sont aussi des caractéristiques d'une carte : après le nom d'une carte reconnue, dans une
# liste de caractéristiques (entre parenthèses, après une virgule, « PoE support », « PoE enabled »), ils ne
# l'écartent pas : « ROCK 5T … (PoE Not Installed) », « Raspberry Pi 5 16GB RAM, …, PCIe 2.0, 2x USB 3.0 ».
TECHNOS = frozenset(("poe", "pcie", "pci", "m.2", "nvme", "ssd", "usb", "hdmi", "rtc", "emmc", "touch", "wifi",
                     "wi-fi", "bluetooth", "ethernet", "sata", "lte", "can"))
_APPUI_AVANT = re.compile(r"(?:supports?|supporting|unterstützt|onboard|on-board|integrated|built-in)\s*$")
_APPUI_APRES = re.compile(r"^[sx+]?\s*(?:support(?:ed)?|enabled|ready|capable|onboard|on-board|not installed|対応)")


def _caracteristique(t: str, debut: int, fin: int, depuis: int) -> bool:
    """Le mot placé en t[debut:fin] est-il cité comme caractéristique de la carte dont le nom commence en « depuis » ?"""
    if debut <= depuis:
        return False                      # avant le nom de la carte : « PoE HAT … Raspberry Pi 5 »
    entre = t[depuis:debut]
    if " + " in t[depuis:]:
        return False                      # « Pi 5 (8GB RAM), boîtier, 512GB SSD + accessoires » : un lot
    ouvertes = sum(entre.count(c) for c in "([（") - sum(entre.count(c) for c in ")]）")
    if ouvertes > 0:
        return True                       # entre parenthèses
    if any(c in entre for c in ",，、|"):
        return True                       # dans une liste séparée par des virgules
    return bool(_APPUI_AVANT.search(t[:debut]) or _APPUI_APRES.search(t[fin:]))


class Catalogue:
    """Le mot-clé le plus long trouvé dans le titre l'emporte ; un mot d'exclusion écarte le produit.

    modeles : [(code, [mots-clés])] des modèles actifs de familles actives ; exclusions : [mots].
    Un mot d'exclusion est cherché comme mot entier (au singulier ou au pluriel en s/x).
    Deux finesses de position (1.9.0) : un nom de carte placé après « for / pour / für… » désigne la carte
    d'accueil d'un accessoire, pas le produit ; un mot d'exclusion qui est une caractéristique (TECHNOS) ne
    compte pas quand il est cité comme telle après le nom de la carte.
    """

    def __init__(self, modeles: list, exclusions: list):
        self.modeles = [(code, [normaliser(k) for k in mots if normaliser(k)]) for code, mots in modeles]
        self._ex = [(normaliser(m), re.compile(rf"(?:^|[^{_LETTRE}])({re.escape(normaliser(m))})[sx]?(?:[^{_LETTRE}]|$)"))
                    for m in exclusions if normaliser(m)]

    def exclu(self, texte: str) -> Optional[str]:
        t = normaliser(texte)
        return next((m for m, rx in self._ex if rx.search(t)), None)

    def _exclu_apres(self, t: str, depuis: int) -> Optional[str]:
        """Premier mot d'exclusion qui écarte vraiment la carte dont le nom commence en « depuis »."""
        for mot, rx in self._ex:
            for m in rx.finditer(t):
                if mot in POUR or mot == "用":
                    if m.start(1) > depuis:
                        continue          # « ZimaBoard 2 - mini-serveur pour vos idées » : le nom vient avant
                elif mot in TECHNOS and _caracteristique(t, m.start(1), m.end(1), depuis):
                    continue
                return mot
        return None

    def classer(self, titre: str, sans_exclusion: bool = False) -> Verdict:
        t = normaliser(titre)
        if not t:
            return Verdict()
        pour = _POUR.search(t)
        borne = pour.start(1) if pour else len(t)        # un nom de carte après ce point : carte d'accueil
        yo = t.find("用")                                 # japonais : « Raspberry Pi 5用ケース », le nom vient avant
        best: Optional[tuple] = None                      # (code, mot-clé, position) du produit
        accueil: Optional[tuple] = None                   # idem pour une carte seulement citée comme carte d'accueil
        for code, mots in self.modeles:
            for kw in mots:
                i = trouver(t, kw)
                if i < 0:
                    continue
                if i < borne and not (yo >= 0 and i < yo):
                    if best is None or len(kw) > len(best[1]):
                        best = (code, kw, i)
                elif accueil is None or len(kw) > len(accueil[1]):
                    accueil = (code, kw, i)
        if best is None and accueil is not None:
            if not sans_exclusion:
                return Verdict(exclu=pour.group(1) if pour and accueil[2] >= borne else "用", accueil=True)
            best = accueil
        if not sans_exclusion:
            # un mot exclu placé après le début du mot-clé gagnant ne compte pas (« Grove AI HAT », « ESP32-PoE ») ;
            # en tête du mot-clé (une marque exclue à la main, par exemple), il écarte toujours le produit
            reste = t.replace(best[1], re.match(r"[^\s-]*", best[1]).group()) if best else t
            reste = _KIT_CARTE.sub(lambda m: " " * len(m.group()), reste)
            x = self._exclu_apres(reste, best[2]) if best else self.exclu(reste)
            if x:
                return Verdict(exclu=x)
        return Verdict(code=best[0], mot=best[1]) if best else Verdict()

    @classmethod
    def depuis_base(cls, db) -> "Catalogue":
        cache = getattr(db, "_catalogue_cache", None)
        if cache and cache[0] == db.catalogue_version:
            return cache[1]
        rows = db.q("SELECT m.code, m.mots_cles FROM modeles m JOIN familles f ON f.cle=m.famille "
                    "WHERE m.actif=1 AND f.active=1 ORDER BY f.rang, m.rang")
        cat = cls([(r["code"], _json.loads(r["mots_cles"])) for r in rows],
                  [r["mot"] for r in db.q("SELECT mot FROM exclusions ORDER BY mot")])
        db._catalogue_cache = (db.catalogue_version, cat)
        return cat


class CatalogueHistorique:
    """Classement de la première version (expressions régulières), gardé pour les commandes en ligne."""

    def exclu(self, texte: str) -> Optional[str]:
        return "accessoire" if is_accessory(texte) else None

    def classer(self, titre: str, sans_exclusion: bool = False) -> Verdict:
        code = classify(titre)
        if code:
            return Verdict(code=code)
        return Verdict(exclu=self.exclu(titre))
