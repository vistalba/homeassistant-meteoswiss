# Functional Specification Document — MeteoSwiss Solar- & PV-Prognose

| Feld | Wert |
|------|------|
| Dokument | FSD-MeteoSwiss-Solar-PV-Forecast |
| Version | 0.2 (Entwurf) |
| Datum | 2026-12-05 |
| Status | Zur Prüfung |
| Komponenten | Integration `homeassistant-meteoswiss`, Client-Bibliothek `hamsclientfork` |

## Inhaltsverzeichnis

1. [Introduction](#1-introduction)
2. [Product Overview](#2-product-overview)
3. [Functional Requirements](#3-functional-requirements)
4. [User Interface Requirements](#4-user-interface-requirements)
5. [Non-Functional Requirements](#5-non-functional-requirements)
6. [System Behavior & Error Handling](#6-system-behavior--error-handling)
7. [Approval & Sign-Off](#7-approval--sign-off)
8. [Appendices](#8-appendices)

---

## 1. Introduction

### 1.1 Purpose

Dieses Dokument spezifiziert die Erweiterung der Home-Assistant-Integration MeteoSwiss um

- (a) eine stündliche **Strahlungsprognose** (Global-, Diffusstrahlung, Sonnenscheindauer) für die konfigurierte Postleitzahl und
- (b) eine stündliche **PV-Ertragsprognose** pro PV-Anlage, die im Home Assistant **Energy Dashboard** als Solarprognose für den aktuellen und die folgenden Tage angezeigt wird.

Zielgruppe: Entwickler und Tester der Integration sowie der Maintainer des Repositories.

### 1.2 Scope

**Im Umfang:**
- Bezug der offiziellen MeteoSwiss-Lokalprognosen (Open Government Data, OGD) für einen PLZ-Punkt.
- Bereitstellung von Strahlungs-Sensoren mit stündlicher Prognose als Attribut.
- Konfiguration einer oder mehrerer PV-Flächen (Leistung, Neigung, Ausrichtung, Systemwirkungsgrad).
- Berechnung der stündlichen PV-Ertragsprognose und Bereitstellung als Solarprognose-Quelle für das Energy Dashboard.
- Sensoren für die prognostizierte Tagesproduktion (heute, morgen) und die aktuelle Stunde.

**Nicht im Umfang:**
- Verarbeitung der Rohmodelle ICON-CH1/CH2 (GRIB2).
- Drittanbieter-Prognosen (z. B. Open-Meteo, Forecast.Solar, Solcast).
- Verschattungsmodelle (Horizont, Gebäude, Bäume) und Schneebedeckung.
- Automatische Kalibrierung anhand gemessener PV-Produktion — in diesem Release nicht enthalten, aber vorbereitet und als spätere Option spezifiziert (FR-3.6.2, FR-3.6.3).
- API-Endpunktspezifikationen und Datenstrukturen (siehe Referenzen in 1.4).

### 1.3 Definitions, Acronyms & Abbreviations

| Begriff | Definition |
|---------|-----------|
| FSD | Functional Specification Document |
| OGD | Open Government Data — frei nutzbare Daten des Bundes |
| STAC | SpatioTemporal Asset Catalog — Katalog, über den die OGD-Dateien gefunden werden |
| Lokalprognose | MeteoSwiss-Punktprognose (Collection `ch.meteoschweiz.ogd-local-forecasting`), stündlich aktualisiert, 9 Tage Horizont |
| Punkt | Prognoseort, identifiziert durch Punkttyp und Punkt-ID (Typ 1 = Station, 2 = PLZ-Zentrum, 3 = Bergpunkt) |
| Prognoselauf | Ein Satz Prognosedateien mit gemeinsamer Ausgabezeit (stündlich, 00–23 UTC) |
| GHI | Globalstrahlung auf horizontale Fläche, Parameter `gre000h0`, W/m², Stundenmittel |
| DHI | Diffusstrahlung auf horizontale Fläche, Parameter `ods000h0`, W/m², Stundenmittel |
| SSD | Sonnenscheindauer, Parameter `sre000h0`, Minuten pro Stunde |
| POA | Plane of Array — Einstrahlung auf die geneigte Modulfläche |
| kWp | Nennleistung einer PV-Anlage unter Standard-Testbedingungen |
| PR | Performance Ratio — Systemwirkungsgrad (Verluste Wechselrichter, Kabel, Temperatur, Verschmutzung) |
| Azimut | Ausrichtung der Modulfläche in Grad; 0° = Nord, 90° = Ost, 180° = Süd, 270° = West |
| Neigung | Winkel der Modulfläche gegenüber der Horizontalen; 0° = flach, 90° = senkrecht |
| UTC / LT | Koordinierte Weltzeit / Lokalzeit Schweiz (UTC+1 Winter, UTC+2 Sommer) |
| Energy Dashboard | Home-Assistant-Ansicht für Energieflüsse inkl. Solarprognose |
| MoSCoW | Must / Should / Could / Won't |

### 1.4 References

| Dokument | Version | Ort |
|----------|---------|-----|
| MeteoSwiss OGD Dokumentation — Lokalprognosen | Stand 2026-12 | opendatadocs.meteoswiss.ch → E4 Local forecast data |
| MeteoSwiss OGD Metadaten Parameter | laufend | `ogd-local-forecasting_meta_parameters.csv` |
| MeteoSwiss OGD Metadaten Punkte | laufend | `ogd-local-forecasting_meta_point.csv` |
| Home Assistant Developer Docs — Energy Platform (Solar Forecast) | laufend | developers.home-assistant.io |
| API-Spezifikation Client-Bibliothek | noch zu erstellen | `hamsclientfork/docs/API-Spec-hamsclientfork.md` |
| README Integration | 1.4.0 | `README.md` |

### 1.5 Document Conventions

- **SHALL / MUST** — verpflichtend; ohne Erfüllung keine Abnahme.
- **SHOULD** — erwartet; Abweichung nur mit Begründung.
- **MAY / COULD** — optional.
- **WON'T** — in diesem Release ausgeschlossen.

Prioritäten nach MoSCoW. IDs: `FR-x.y.z` (funktional), `UC-x.y.z` (Use Case), `UI-x.y.z` (Oberfläche), `NFR-x.y.z` (nicht-funktional), `BR-x.y.za` (Geschäftsregel). Alle Diagramme in Mermaid.

---

## 2. Product Overview

### 2.1 Product Perspective

Erweiterung einer bestehenden Integration. Die Integration liefert heute Wetterentität, Echtzeitmesswerte und Wetterprognose für eine PLZ. Neu kommt ein zweiter, unabhängiger Datenpfad für die OGD-Lokalprognose hinzu. Bestehende Funktionen bleiben unverändert.

```mermaid
graph TB
    User([Home-Assistant-Benutzer])
    HA[Home Assistant Core]
    ED[Energy Dashboard]
    INT[Integration MeteoSwiss]
    CLI[Client-Bibliothek hamsclientfork]
    STAC[MeteoSwiss OGD Katalog STAC]
    FILES[MeteoSwiss OGD Prognosedateien]
    APP[MeteoSwiss App-Prognose bestehend]

    User -->|konfiguriert PLZ und PV-Flächen| INT
    INT -->|nutzt| CLI
    CLI -->|sucht neuesten Prognoselauf| STAC
    CLI -->|liest Werte des PLZ-Punkts| FILES
    CLI -->|bestehende Wetterprognose| APP
    INT -->|Sensoren und Attribute| HA
    INT -->|Solarprognose Wh pro Stunde| ED
    User -->|betrachtet| ED
```

### 2.2 Product Functions (High-Level)

- Auflösung der konfigurierten PLZ auf einen OGD-Prognosepunkt.
- Stündlicher Abruf der neuesten Lokalprognose für GHI, DHI, SSD und optional Lufttemperatur.
- Sensoren für aktuelle Strahlung und Prognose der nächsten 9 Tage (Attribut).
- Tagessummen Einstrahlung heute und morgen.
- Erfassung von PV-Flächen (kWp, Neigung, Azimut, PR).
- Berechnung des stündlichen PV-Ertrags pro Fläche und gesamt.
- Bereitstellung als Solarprognose im Energy Dashboard.

### 2.3 User Classes & Characteristics

| Benutzerklasse | Beschreibung | Zugriff | Technisches Niveau |
|----------------|--------------|---------|--------------------|
| HA-Administrator | Installiert und konfiguriert die Integration und PV-Flächen | Voll | Mittel–Hoch |
| HA-Benutzer | Betrachtet Dashboards, Energy Dashboard, nutzt Sensoren in Automationen | Lesend | Niedrig–Mittel |
| Automationen | Lesen Sensorwerte (z. B. Verbraucher bei hoher Prognose starten) | Lesend | — |

### 2.4 Operating Environment

- **Plattform:** Home Assistant Core (aktuelle und zwei vorangehende Hauptversionen), installiert via HACS.
- **Hardware:** inkl. Raspberry Pi 4 mit SD-Karte und eingeschränkter Bandbreite.
- **Netzwerk:** Ausgehender HTTPS-Zugriff auf data.geo.admin.ch; kein API-Schlüssel.
- **Geografie:** Nur Schweiz und Liechtenstein (Abdeckung der Lokalprognose).

### 2.5 Constraints

- **Datenquelle:** Ausschliesslich MeteoSwiss OGD; Nutzungsbedingungen OGD (Quellenangabe MeteoSwiss).
- **Dateigrösse:** Stündliche Prognosedateien enthalten alle ca. 5800 Punkte und sind bis 33 MB gross. Vollständiges Herunterladen pro Stunde und Parameter ist für den Zielbetrieb unzulässig (siehe NFR-5.1.2).
- **Zeitbasis:** Zeitstempel der Prognosedateien sind UTC (laut offizieller Dokumentation). Stundenwerte sind dem **Ende** des Intervalls zugeordnet (Konvention der MeteoSwiss-Bodenmessdaten). Beispiel: Zeitstempel 08:00 UTC = Mittel 07:00–08:00 UTC = 08:00–09:00 LT im Winter.
- **Zeichensatz:** Metadatendateien Latin-1.
- **Horizontale Strahlung:** GHI und DHI beziehen sich auf die horizontale Fläche; eine Umrechnung auf die Modulfläche ist zwingend.
- **Kompatibilität:** Bestehende Konfigurationen und Entitäts-IDs bleiben unverändert.

### 2.6 Assumptions & Dependencies

**Annahmen (ungeprüft, zu bestätigen):**
- A1: Jede gültige Schweizer PLZ hat mindestens einen Punkt vom Typ 2 in den Punkt-Metadaten. Hat eine PLZ mehrere Punkte, ist der erste (niedrigste Punkt-ID) repräsentativ.
- A2: Die Zeilen der Prognosedateien bleiben nach Punkttyp und Punkt-ID (als Text) sortiert. Dies wurde am 2026-12-05 beobachtet, ist aber nicht dokumentiert.
- A3: Der Datenserver unterstützt weiterhin Teilabrufe von Dateien (byte ranges). Am 2026-12-05 beobachtet.
- A4: Ein isotropes Diffusmodell und eine pauschale PR genügen für eine Genauigkeit, die für die Haushaltsplanung nutzbar ist (Abweichung Tagesertrag typischerweise ±20 % bei korrekter Strahlungsprognose).
- A5: Die Zuordnung «Intervallende» ist korrekt. Stichprobe PLZ 8005 am 2026-12-05 (Sonnenaufgang ca. 08:00 LT, Untergang ca. 16:35 LT): erster Wert > 0 bei 08:00 UTC, letzter Wert > 0 bei 16:00 UTC — konsistent mit UTC/Intervallende.

**Abhängigkeiten:**
- D1: Verfügbarkeit des MeteoSwiss-OGD-Dienstes.
- D2: Home-Assistant-Energy-Platform mit Unterstützung für Solarprognosen von Integrationen.
- D3: Release einer neuen Version von `hamsclientfork` vor der Integration.

---

## 3. Functional Requirements

### 3.1 Feature Breakdown

---

#### FR-3.1: Prognosepunkt-Auflösung

##### FR-3.1.1: PLZ auf Prognosepunkt abbilden

| Feld | Wert |
|------|------|
| **ID** | FR-3.1.1 |
| **Title** | PLZ auf Prognosepunkt abbilden |
| **Description** | Das System SHALL die konfigurierte vierstellige PLZ anhand der Punkt-Metadaten auf genau einen Punkt vom Typ 2 (PLZ-Zentrum) abbilden und Punkt-ID, Name, Höhe sowie Koordinaten speichern. |
| **Priority** | Must |
| **Source** | Benutzeranforderung (a), (b) |
| **Dependencies** | None |

**Acceptance Criteria:**
- GIVEN die PLZ 8005, WHEN die Einrichtung abgeschlossen wird, THEN wird der Punkt 800500 «Zürich» mit Koordinaten 47.387 / 8.521 und Höhe 404 m verwendet.
- GIVEN eine PLZ ohne Punkt vom Typ 2, WHEN die Einrichtung läuft, THEN wird der geografisch nächste Punkt vom Typ 2 zu den konfigurierten Koordinaten verwendet und im Diagnose-Attribut als Ersatzpunkt gekennzeichnet.

**Business Rules:**
- BR-3.1.1a: Bei mehreren Punkten pro PLZ gilt der Punkt mit der niedrigsten Punkt-ID.
- BR-3.1.1b: Die Punkt-Metadaten werden höchstens einmal pro 24 Stunden neu geladen.

##### FR-3.1.2: Manuelle Punktwahl

| Feld | Wert |
|------|------|
| **ID** | FR-3.1.2 |
| **Title** | Manuelle Punktwahl |
| **Description** | Das System MAY dem Administrator erlauben, statt des PLZ-Punkts eine Station (Typ 1) oder einen anderen PLZ-Punkt aus einer Liste zu wählen. |
| **Priority** | Could |
| **Source** | Annahme (Höhenlage, Nebelgrenze) |
| **Dependencies** | FR-3.1.1 |

**Acceptance Criteria:**
- GIVEN die Optionen der Integration, WHEN der Administrator einen anderen Punkt wählt, THEN beziehen sich alle Strahlungs- und PV-Werte ab der nächsten Aktualisierung auf diesen Punkt.

---

#### FR-3.2: Bezug der Lokalprognose

##### FR-3.2.1: Neuesten Prognoselauf ermitteln

| Feld | Wert |
|------|------|
| **ID** | FR-3.2.1 |
| **Title** | Neuesten Prognoselauf ermitteln |
| **Description** | Das System SHALL über den OGD-Katalog den jüngsten verfügbaren Prognoselauf ermitteln, für den alle benötigten Parameter vorliegen. |
| **Priority** | Must |
| **Source** | Benutzeranforderung (a) |
| **Dependencies** | None |

**Acceptance Criteria:**
- GIVEN Läufe 03:00 und 04:00 UTC sind vollständig publiziert, WHEN aktualisiert wird, THEN wird Lauf 04:00 UTC verwendet.
- GIVEN Lauf 05:00 UTC enthält GHI, aber noch nicht DHI, WHEN aktualisiert wird, THEN wird Lauf 04:00 UTC verwendet.
- GIVEN der gefundene Lauf ist identisch mit dem bereits geladenen, WHEN aktualisiert wird, THEN werden keine Prognosedaten erneut abgerufen.

**Business Rules:**
- BR-3.2.1a: Ein Lauf gilt nur als vollständig, wenn GHI, DHI und SSD vorhanden sind; Lufttemperatur ist optional.

##### FR-3.2.2: Punktwerte selektiv abrufen

| Feld | Wert |
|------|------|
| **ID** | FR-3.2.2 |
| **Title** | Punktwerte selektiv abrufen |
| **Description** | Das System SHALL aus jeder Prognosedatei ausschliesslich die Zeilen des konfigurierten Punkts abrufen, ohne die Gesamtdatei herunterzuladen, sofern der Server Teilabrufe unterstützt. |
| **Priority** | Must |
| **Source** | NFR-5.1.2, Constraint Dateigrösse |
| **Dependencies** | FR-3.1.1, FR-3.2.1 |

**Acceptance Criteria:**
- GIVEN ein Server mit Teilabruf-Unterstützung, WHEN die Werte für Punkt 800500 geladen werden, THEN werden pro Parameter höchstens 100 KB übertragen und genau 220 Stundenwerte (± Länge des Laufs) erhalten.
- GIVEN der Server verweigert Teilabrufe, WHEN die Werte geladen werden, THEN fällt das System auf vollständiges Streaming zurück, verwirft alle fremden Zeilen sofort, hält nie mehr als 1 MB der Datei im Speicher und protokolliert eine Warnung einmalig.
- GIVEN die Sortierannahme A2 ist verletzt, WHEN der Teilabruf keinen Treffer liefert, THEN fällt das System auf vollständiges Streaming zurück.

##### FR-3.2.3: Aktualisierungsrhythmus

| Feld | Wert |
|------|------|
| **ID** | FR-3.2.3 |
| **Title** | Aktualisierungsrhythmus |
| **Description** | Das System SHALL höchstens einmal pro Stunde einen neuen Lauf laden und den Katalog höchstens alle 15 Minuten abfragen. |
| **Priority** | Must |
| **Source** | Publikationsrhythmus MeteoSwiss (stündlich) |
| **Dependencies** | FR-3.2.1 |

**Acceptance Criteria:**
- GIVEN Home Assistant läuft 24 Stunden, WHEN die Netzwerkzugriffe gezählt werden, THEN sind es höchstens 96 Katalogabfragen und höchstens 24 Prognoseabrufe pro Parameter.

##### FR-3.2.4: Zeitumrechnung

| Feld | Wert |
|------|------|
| **ID** | FR-3.2.4 |
| **Title** | Zeitumrechnung |
| **Description** | Das System SHALL Zeitstempel als UTC interpretieren, jedem Stundenwert das Intervall [Zeitstempel − 1 h, Zeitstempel) zuordnen und alle Ausgaben zeitzonenbehaftet bereitstellen. |
| **Priority** | Must |
| **Source** | MeteoSwiss OGD Dokumentation, Annahme A5 |
| **Dependencies** | FR-3.2.2 |

**Acceptance Criteria:**
- GIVEN der Rohwert «202612050800;20» für Punkt 800500, WHEN er verarbeitet wird, THEN gilt er für 2026-12-05 08:00–09:00 LT (07:00–08:00 UTC).
- GIVEN der Wechsel auf Sommerzeit am letzten Sonntag im März, WHEN der Tag ausgewertet wird, THEN hat der lokale Tag 23 Stundenwerte und die Tagessumme ist korrekt.
- GIVEN der Wechsel auf Winterzeit, WHEN der Tag ausgewertet wird, THEN hat der lokale Tag 25 Stundenwerte ohne Duplikate.

**Business Rules:**
- BR-3.2.4a: Der Stundenbeginn ist die massgebende Zeit für Prognoseattribute und das Energy Dashboard.

---

#### FR-3.3: Strahlungssensoren

##### FR-3.3.1: Sensor Globalstrahlung

| Feld | Wert |
|------|------|
| **ID** | FR-3.3.1 |
| **Title** | Sensor Globalstrahlung |
| **Description** | Das System SHALL einen Sensor bereitstellen, dessen Zustand die prognostizierte GHI der laufenden Stunde in W/m² ist und dessen Attribut `forecast` die Liste aller zukünftigen Stundenwerte (Stundenbeginn, GHI, DHI, SSD) enthält. |
| **Priority** | Must |
| **Source** | Benutzeranforderung (a) |
| **Dependencies** | FR-3.2.4 |

**Acceptance Criteria:**
- GIVEN es ist 12:30 LT, WHEN der Sensor gelesen wird, THEN entspricht sein Zustand dem Wert für 12:00–13:00 LT.
- GIVEN ein geladener Lauf, WHEN das Attribut gelesen wird, THEN enthält es alle Stunden ab der laufenden Stunde bis Ende des Prognosehorizonts in zeitlicher Reihenfolge.
- GIVEN der Sensor, WHEN er in Home Assistant registriert wird, THEN hat er Geräteklasse Strahlungsintensität, Einheit W/m² und Zustandsklasse Messung.

##### FR-3.3.2: Sensoren Diffusstrahlung und Sonnenscheindauer

| Feld | Wert |
|------|------|
| **ID** | FR-3.3.2 |
| **Title** | Sensoren Diffusstrahlung und Sonnenscheindauer |
| **Description** | Das System SHOULD je einen Sensor für DHI (W/m²) und SSD (min) der laufenden Stunde bereitstellen; beide sind standardmässig deaktiviert. |
| **Priority** | Should |
| **Source** | Benutzeranforderung (a) |
| **Dependencies** | FR-3.3.1 |

**Acceptance Criteria:**
- GIVEN eine Neuinstallation, WHEN die Entitäten angezeigt werden, THEN sind DHI- und SSD-Sensor vorhanden, aber deaktiviert.

##### FR-3.3.3: Tagessummen Einstrahlung

| Feld | Wert |
|------|------|
| **ID** | FR-3.3.3 |
| **Title** | Tagessummen Einstrahlung |
| **Description** | Das System SHALL Sensoren für die horizontale Tageseinstrahlung heute und morgen in kWh/m² bereitstellen (Summe der Stundenmittel des lokalen Kalendertags geteilt durch 1000). |
| **Priority** | Must |
| **Source** | Benutzeranforderung (a) |
| **Dependencies** | FR-3.2.4 |

**Acceptance Criteria:**
- GIVEN die Stundenwerte von Punkt 800500 am 2026-12-05 (Summe 1302 W/m²·h), WHEN der Sensor «heute» gelesen wird, THEN zeigt er 1.30 kWh/m².
- GIVEN Mitternacht LT, WHEN der Tag wechselt, THEN zeigt «heute» den bisherigen «morgen»-Wert des aktuellsten Laufs.

**Business Rules:**
- BR-3.3.3a: «Heute» enthält auch bereits vergangene Stunden des Tages, solange der aktuelle Lauf sie enthält; fehlende vergangene Stunden werden aus dem zuvor geladenen Lauf übernommen.

---

#### FR-3.4: PV-Anlagenkonfiguration

##### FR-3.4.1: PV-Flächen erfassen

| Feld | Wert |
|------|------|
| **ID** | FR-3.4.1 |
| **Title** | PV-Flächen erfassen |
| **Description** | Das System SHALL dem Administrator erlauben, eine bis vier PV-Flächen mit Name, Nennleistung (kWp), Neigung (°), Azimut (°) und PR zu erfassen, zu ändern und zu löschen. |
| **Priority** | Must |
| **Source** | Benutzeranforderung (b) |
| **Dependencies** | None |

**Acceptance Criteria:**
- GIVEN die Optionen der Integration, WHEN eine Fläche «Süd» mit 6.0 kWp, 30°, 180°, PR 0.80 gespeichert wird, THEN erscheint sie in der Flächenliste und wird ab der nächsten Berechnung berücksichtigt.
- GIVEN eine Ost-West-Anlage, WHEN zwei Flächen (90° und 270°) erfasst werden, THEN berechnet das System beide getrennt und summiert sie.
- GIVEN ungültige Werte, WHEN gespeichert wird, THEN erscheint eine Feldmeldung gemäss 6.2 und nichts wird gespeichert.

**Business Rules:**
- BR-3.4.1a: Wertebereiche: kWp 0.1–100; Neigung 0–90; Azimut 0–359; PR 0.50–1.00.
- BR-3.4.1b: Vorgabewerte: Neigung 30°, Azimut 180°, PR 0.80.
- BR-3.4.1c: Ohne erfasste Fläche werden keine PV-Entitäten und keine Energy-Dashboard-Quelle angeboten.

---

#### FR-3.5: PV-Ertragsprognose

##### FR-3.5.1: Stündlicher Ertrag pro Fläche

| Feld | Wert |
|------|------|
| **ID** | FR-3.5.1 |
| **Title** | Stündlicher Ertrag pro Fläche |
| **Description** | Das System SHALL für jede Prognosestunde und jede Fläche die Einstrahlung auf die Modulfläche (POA) aus GHI, DHI, Sonnenstand zur Intervallmitte, Neigung und Azimut bestimmen und daraus den Ertrag in Wh als Produkt aus kWp, POA/1000 und PR berechnen. |
| **Priority** | Must |
| **Source** | Benutzeranforderung (b) |
| **Dependencies** | FR-3.2.4, FR-3.4.1 |

**Acceptance Criteria:**
- GIVEN eine Fläche mit Neigung 0°, WHEN berechnet wird, THEN ist POA gleich GHI (± 1 W/m²).
- GIVEN die Sonne steht unter dem Horizont, WHEN berechnet wird, THEN ist der Ertrag 0 Wh.
- GIVEN die Sonne steht hinter der Modulebene, WHEN berechnet wird, THEN trägt nur der diffuse und reflektierte Anteil bei.
- GIVEN GHI 500 W/m², DHI 100 W/m², 6 kWp, PR 0.80, Fläche senkrecht zur Sonne, WHEN berechnet wird, THEN liegt der Ertrag über dem Ertrag einer horizontalen Fläche bei sonst gleichen Werten.
- GIVEN ein Referenzdatensatz von 10 Stunden, WHEN die POA-Werte mit einer anerkannten Referenzbibliothek (isotropes Modell) verglichen werden, THEN beträgt die Abweichung höchstens 2 %.

**Business Rules:**
- BR-3.5.1a: Direktstrahlung horizontal = GHI − DHI, nie negativ.
- BR-3.5.1b: Bei Sonnenhöhe unter 3° wird die Direktstrahlung auf null gesetzt, um Überhöhungen am Horizont zu vermeiden.
- BR-3.5.1c: Bodenreflexion (Albedo) 0.2.
- BR-3.5.1d: Der Ertrag pro Stunde ist auf kWp × 1000 Wh begrenzt.

##### FR-3.5.2: Temperaturkorrektur

| Feld | Wert |
|------|------|
| **ID** | FR-3.5.2 |
| **Title** | Temperaturkorrektur |
| **Description** | Das System COULD den Ertrag anhand der prognostizierten Lufttemperatur (`tre200h0`) und eines Temperaturkoeffizienten korrigieren; ist die Korrektur aktiv, wird die PR-Vorgabe auf 0.85 angehoben. |
| **Priority** | Could |
| **Source** | Annahme A4 |
| **Dependencies** | FR-3.5.1 |

**Acceptance Criteria:**
- GIVEN Temperaturkorrektur aktiv und Lufttemperatur 30 °C bei voller Einstrahlung, WHEN berechnet wird, THEN ist der Ertrag tiefer als ohne Korrektur.

##### FR-3.5.3: PV-Sensoren

| Feld | Wert |
|------|------|
| **ID** | FR-3.5.3 |
| **Title** | PV-Sensoren |
| **Description** | Das System SHALL Sensoren bereitstellen für: prognostizierte Produktion heute (kWh), morgen (kWh), verbleibend heute (kWh), laufende Stunde (Wh) und nächste Stunde (Wh) — jeweils als Summe aller Flächen. Das Attribut `forecast` enthält die Stundenwerte in Wh. |
| **Priority** | Must |
| **Source** | Benutzeranforderung (b) |
| **Dependencies** | FR-3.5.1 |

**Acceptance Criteria:**
- GIVEN zwei Flächen, WHEN die Summe aller Stundenwerte des Tages gebildet wird, THEN entspricht sie dem Sensor «heute» (± 0.01 kWh).
- GIVEN es ist 14:00 LT, WHEN «verbleibend heute» gelesen wird, THEN enthält er nur Stunden ab 14:00 LT.
- GIVEN die Sensoren, WHEN sie registriert werden, THEN haben sie die Geräteklasse Energie; sie haben **keine** Zustandsklasse für Langzeitstatistik, damit Prognosen nicht als gemessene Produktion verbucht werden.

##### FR-3.5.4: Energy-Dashboard-Solarprognose

| Feld | Wert |
|------|------|
| **ID** | FR-3.5.4 |
| **Title** | Energy-Dashboard-Solarprognose |
| **Description** | Das System SHALL sich als Solarprognose-Quelle beim Energy Dashboard registrieren und auf Anfrage die stündlichen Ertragswerte (Wh pro Stundenbeginn) aller Flächen des Konfigurationseintrags liefern, ab Beginn des aktuellen lokalen Tages bis Ende des Prognosehorizonts. |
| **Priority** | Must |
| **Source** | Benutzeranforderung (b) |
| **Dependencies** | FR-3.5.1 |

**Acceptance Criteria:**
- GIVEN mindestens eine Fläche ist erfasst, WHEN im Energy Dashboard bei der Solaranlage eine Prognose hinzugefügt wird, THEN erscheint der MeteoSwiss-Eintrag zur Auswahl.
- GIVEN die Quelle ist ausgewählt, WHEN das Energy Dashboard für heute angezeigt wird, THEN zeigt die Prognoselinie die stündlichen Werte inklusive bereits vergangener Stunden des Tages.
- GIVEN das Energy Dashboard für morgen, WHEN es angezeigt wird, THEN ist die Prognose für alle Stunden vorhanden.
- GIVEN noch keine Prognose geladen ist, WHEN das Energy Dashboard anfragt, THEN wird «keine Daten» geliefert, ohne Fehlermeldung.

**Business Rules:**
- BR-3.5.4a: Vergangene Stunden des heutigen Tages stammen aus dem jüngsten Lauf, der sie noch enthielt (siehe BR-3.3.3a), damit der Vergleich Prognose vs. Ist ganztägig möglich ist.

---

#### FR-3.6: Erweiterungen

##### FR-3.6.1: Prognose-Unsicherheit

| Feld | Wert |
|------|------|
| **ID** | FR-3.6.1 |
| **Title** | Prognose-Unsicherheit |
| **Description** | Das System WON'T in diesem Release Quantile (10 %/90 %) für die PV-Prognose liefern, da MeteoSwiss für Strahlung keine Quantile publiziert. |
| **Priority** | Won't |
| **Source** | Datenlage |
| **Dependencies** | None |

**Acceptance Criteria:**
- GIVEN dieses Release, WHEN die Entitäten geprüft werden, THEN existieren keine Quantil-Sensoren für Strahlung oder PV.

##### FR-3.6.2: Automatische Kalibrierung (Option, Folge-Release)

| Feld | Wert |
|------|------|
| **ID** | FR-3.6.2 |
| **Title** | Automatische Kalibrierung |
| **Description** | Das System WON'T die Kalibrierung in diesem Release ausliefern. In einem Folge-Release SHALL sie als **optionale, standardmässig deaktivierte** Funktion verfügbar sein: Der Administrator wählt pro Konfigurationseintrag einen Energiesensor der gemessenen PV-Produktion; das System passt daraus einen Korrekturfaktor pro Fläche bzw. gesamt an, der die konfigurierte PR ergänzt. |
| **Priority** | Won't (dieses Release) / Should (Folge-Release) |
| **Source** | Benutzeranforderung |
| **Dependencies** | FR-3.5.4, FR-3.6.3 |

**Acceptance Criteria:**
- GIVEN dieses Release, WHEN eine PV-Messung vorhanden ist, THEN bleibt die PR unverändert auf dem konfigurierten Wert.
- GIVEN Folge-Release und Option deaktiviert, WHEN berechnet wird, THEN ist das Ergebnis identisch mit dem Ergebnis ohne Kalibrierfunktion.
- GIVEN Folge-Release, Option aktiv und mindestens 14 Tage Prognose- und Messhistorie, WHEN kalibriert wird, THEN sinkt die mittlere absolute Abweichung der Tagesprognose gegenüber der Messung im Vergleich zur unkalibrierten Prognose.
- GIVEN Folge-Release, WHEN der Administrator die Kalibrierung zurücksetzt, THEN gilt wieder ausschliesslich die konfigurierte PR.

**Business Rules:**
- BR-3.6.2a: Der Korrekturfaktor ist auf 0.5–1.5 begrenzt.
- BR-3.6.2b: Tage mit Messlücken, Abregelung oder Schneebedeckung (Ertrag < 5 % der Prognose bei hoher Einstrahlung) werden ausgeschlossen.
- BR-3.6.2c: Die Kalibrierung verändert nie die vom Administrator eingegebenen Flächenwerte; der Faktor wird separat gespeichert und angezeigt.

##### FR-3.6.3: Vorbereitung Kalibrierung

| Feld | Wert |
|------|------|
| **ID** | FR-3.6.3 |
| **Title** | Vorbereitung Kalibrierung |
| **Description** | Das System SHALL bereits in diesem Release die Voraussetzungen für FR-3.6.2 schaffen: Die stündliche PV-Prognose pro Fläche wird als Historie der letzten 30 Tage lokal gespeichert, und die Ertragsberechnung sieht einen Korrekturfaktor pro Fläche vor (fest 1.0). |
| **Priority** | Should |
| **Source** | Benutzeranforderung (Kalibrierung später als Option) |
| **Dependencies** | FR-3.5.1 |

**Acceptance Criteria:**
- GIVEN 30 Tage Betrieb, WHEN die Historie geprüft wird, THEN liegen für jede Stunde die zuletzt gültigen Prognosewerte pro Fläche vor; ältere Einträge sind entfernt.
- GIVEN Korrekturfaktor 1.0, WHEN berechnet wird, THEN ist das Ergebnis identisch mit FR-3.5.1.

---

### 3.2 Use Cases

#### UC-3.2.1: Strahlungsprognose aktivieren

| Feld | Wert |
|------|------|
| **ID** | UC-3.2.1 |
| **Title** | Strahlungsprognose aktivieren |
| **Actor(s)** | HA-Administrator |
| **Preconditions** | Integration installiert; PLZ konfiguriert |
| **Postconditions** | Strahlungssensoren liefern Werte |
| **Priority** | Must |
| **Related Requirements** | FR-3.1.1, FR-3.2.1–FR-3.2.4, FR-3.3.1–FR-3.3.3 |

**Main Flow:**
1. Administrator richtet die Integration ein oder aktualisiert sie auf die neue Version.
2. System ermittelt den Prognosepunkt zur PLZ.
3. System ermittelt den neuesten vollständigen Lauf und lädt die Punktwerte.
4. System erstellt die Strahlungssensoren und füllt Zustand und Prognoseattribut.

**Alternative Flows:**
- **2a.** PLZ hat keinen eigenen Punkt: System wählt den nächstgelegenen Punkt vom Typ 2 und kennzeichnet ihn (FR-3.1.1).
- **3a.** Neuester Lauf unvollständig: System verwendet den vorherigen Lauf (FR-3.2.1).

**Exception Flows:**
- **E1.** Datendienst nicht erreichbar: Sensoren werden «nicht verfügbar», Wiederholung gemäss 6.2 (OGD_001).
- **E2.** Punkt-Metadaten nicht lesbar: Einrichtung bricht mit Meldung OGD_004 ab; bestehende Funktionen bleiben aktiv.

```mermaid
sequenceDiagram
    actor Admin
    participant INT as Integration
    participant CLI as Client-Bibliothek
    participant STAC as OGD Katalog
    participant FILES as OGD Dateien

    Admin->>INT: Einrichtung mit PLZ
    INT->>CLI: Prognosepunkt zur PLZ
    CLI->>FILES: Punkt-Metadaten (max. 1x täglich)
    FILES-->>CLI: Punktliste
    CLI-->>INT: Punkt 800500
    INT->>CLI: Prognose für Punkt
    CLI->>STAC: Neuester vollständiger Lauf
    STAC-->>CLI: Lauf 04:00 UTC
    CLI->>FILES: Teilabruf GHI, DHI, SSD für Punkt
    FILES-->>CLI: Stundenwerte UTC
    CLI-->>INT: Zeitreihen
    INT->>INT: UTC zu Lokalzeit, Tagessummen
    INT-->>Admin: Sensoren verfügbar
```

---

#### UC-3.2.2: PV-Fläche konfigurieren

| Feld | Wert |
|------|------|
| **ID** | UC-3.2.2 |
| **Title** | PV-Fläche konfigurieren |
| **Actor(s)** | HA-Administrator |
| **Preconditions** | UC-3.2.1 erfolgreich |
| **Postconditions** | PV-Sensoren und Energy-Dashboard-Quelle verfügbar |
| **Priority** | Must |
| **Related Requirements** | FR-3.4.1, FR-3.5.1, FR-3.5.3 |

**Main Flow:**
1. Administrator öffnet die Optionen der Integration und wählt «PV-Flächen».
2. System zeigt die Liste der Flächen (leer bei Erstkonfiguration).
3. Administrator fügt eine Fläche mit Name, kWp, Neigung, Azimut und PR hinzu.
4. System validiert und speichert, berechnet den Ertrag neu und erstellt die PV-Sensoren.

**Alternative Flows:**
- **3a.** Administrator ändert oder löscht eine bestehende Fläche; das System berechnet sofort neu.
- **3b.** Administrator löscht die letzte Fläche; das System entfernt PV-Sensoren und die Energy-Dashboard-Quelle (BR-3.4.1c).

**Exception Flows:**
- **E1.** Wert ausserhalb Bereich: Feldmeldung CFG_001, keine Speicherung.
- **E2.** Mehr als vier Flächen: Meldung CFG_002.

---

#### UC-3.2.3: Solarprognose im Energy Dashboard verwenden

| Feld | Wert |
|------|------|
| **ID** | UC-3.2.3 |
| **Title** | Solarprognose im Energy Dashboard verwenden |
| **Actor(s)** | HA-Administrator, HA-Benutzer |
| **Preconditions** | UC-3.2.2 erfolgreich; Solarproduktion im Energy Dashboard eingerichtet |
| **Postconditions** | Prognose wird neben der gemessenen Produktion angezeigt |
| **Priority** | Must |
| **Related Requirements** | FR-3.5.4 |

**Main Flow:**
1. Administrator öffnet die Energy-Einstellungen und bearbeitet die Solaranlage.
2. Administrator aktiviert «Prognose» und wählt den MeteoSwiss-Eintrag.
3. Benutzer öffnet das Energy Dashboard.
4. Home Assistant fragt die Prognose an; das System liefert Wh pro Stunde.
5. Das Dashboard zeigt Prognose und Ist-Produktion für heute; Folgetage zeigen nur die Prognose.

**Alternative Flows:**
- **4a.** Prognose wurde seit der letzten Anfrage aktualisiert: Das System liefert die neuen Werte, vergangene Stunden bleiben stabil (BR-3.5.4a).

**Exception Flows:**
- **E1.** Keine Prognose vorhanden (z. B. kurz nach Neustart): Das System liefert «keine Daten»; das Dashboard zeigt keine Prognoselinie.

```mermaid
sequenceDiagram
    actor User as Benutzer
    participant ED as Energy Dashboard
    participant INT as Integration
    participant CO as Prognose-Koordinator

    User->>ED: Dashboard öffnen
    ED->>INT: Solarprognose für Eintrag
    INT->>CO: Aktuelle Ertragsreihe
    alt Prognose vorhanden
        CO-->>INT: Wh pro Stunde ab heute 00:00 LT
        INT-->>ED: Stundenwerte
        ED-->>User: Prognose und Ist-Produktion
    else keine Prognose
        CO-->>INT: leer
        INT-->>ED: keine Daten
        ED-->>User: nur Ist-Produktion
    end
```

---

### 3.3 Feature Interaction Map

```mermaid
graph LR
    P[FR-3.1 Punktauflösung] --> F[FR-3.2 Prognosebezug]
    F --> T[FR-3.2.4 Zeitumrechnung]
    T --> R[FR-3.3 Strahlungssensoren]
    T --> E[FR-3.5.1 Ertragsberechnung]
    C[FR-3.4 PV-Flächen] --> E
    E --> S[FR-3.5.3 PV-Sensoren]
    E --> D[FR-3.5.4 Energy Dashboard]
    E -.optional.-> K[FR-3.5.2 Temperaturkorrektur]
```

---

## 4. User Interface Requirements

Die Integration hat keine eigenen Bildschirme; die Oberfläche besteht aus Einrichtungs- und Optionsdialogen von Home Assistant sowie Entitäten.

### 4.1 Screen Inventory

| Dialog / Ansicht | Zweck | Zugriff | Einstieg |
|------------------|-------|---------|----------|
| Einrichtung (bestehend) | Koordinaten, PLZ, Namen | Administrator | Geräte & Dienste → Integration hinzufügen |
| Optionen → Strahlungsprognose | Aktivieren, Punktwahl (FR-3.1.2) | Administrator | Integration → Konfigurieren |
| Optionen → PV-Flächen | Flächen auflisten, hinzufügen, ändern, löschen | Administrator | Integration → Konfigurieren |
| Energy-Einstellungen | Prognosequelle auswählen | Administrator | Einstellungen → Dashboards → Energie |
| Gerät «MeteoSwiss Strahlung» | Anzeige der Strahlungs- und PV-Sensoren | Alle | Geräte & Dienste |

### 4.2 Navigation Flow

```mermaid
graph TD
    A[Integration Konfigurieren] --> B{Menü}
    B --> C[Strahlungsprognose]
    B --> D[PV-Flächen]
    B --> E[Bestehende Optionen]
    D --> F[Fläche hinzufügen]
    D --> G[Fläche bearbeiten]
    D --> H[Fläche löschen]
    F --> D
    G --> D
    H --> D
    C --> B
```

### 4.3 Screen Descriptions

**Optionen → Strahlungsprognose**
- Elemente: Schalter «Strahlungsprognose aktiv» (Vorgabe: ein), Anzeige des ermittelten Punkts (Name, PLZ, Höhe), optional Auswahl eines anderen Punkts.
- Validierung: beim Absenden; ungültige Punktwahl nicht möglich, da nur Listenauswahl.

**Optionen → PV-Flächen**
- Liste: Name, kWp, Neigung, Azimut, PR je Fläche.
- Formular «Fläche»: Name (Text, Pflicht, eindeutig), kWp (Zahl, 0.1–100, Schritt 0.01), Neigung (Schieberegler 0–90), Azimut (Zahl 0–359 mit Hilfetext «180 = Süd»), PR (Zahl 0.50–1.00, Vorgabe 0.80), optional Temperaturkorrektur (FR-3.5.2).
- Validierung beim Absenden mit Feldmeldungen (6.2).
- Alle Beschriftungen in Deutsch, Französisch, Italienisch und Englisch.

**Entitäten**
- Strahlungssensoren und PV-Sensoren gruppiert unter einem Gerät pro Konfigurationseintrag.
- Diagnose-Attribute: Punkt-ID, Laufzeitpunkt (UTC und LT), Zeitpunkt der letzten erfolgreichen Aktualisierung.

### 4.4 Accessibility Requirements

| ID | Requirement | Priority |
|----|------------|----------|
| UI-4.4.1 | Ausschliesslich Standard-Dialogelemente von Home Assistant verwenden (erben Tastaturbedienung und Screenreader-Unterstützung) | Must |
| UI-4.4.2 | Jedes Formularfeld hat Beschriftung und Hilfetext mit Einheit | Must |
| UI-4.4.3 | Übersetzungen für DE, FR, IT, EN vollständig | Should |

---

## 5. Non-Functional Requirements

### 5.1 Performance

| ID | Requirement | Target | Measurement Method |
|----|------------|--------|-------------------|
| NFR-5.1.1 | Dauer einer Prognoseaktualisierung (3 Parameter) | < 10 s bei 10 Mbit/s | Zeitmessung im Debug-Log |
| NFR-5.1.2 | Übertragene Datenmenge pro Aktualisierung bei Teilabruf | < 500 KB | Protokollierte Byte-Zähler |
| NFR-5.1.3 | Übertragene Datenmenge pro Tag bei Teilabruf | < 15 MB | Summe über 24 h |
| NFR-5.1.4 | Arbeitsspeicher-Spitze während Aktualisierung | < 20 MB zusätzlich, auch im Rückfall-Streaming | Speicherprofil auf Raspberry Pi 4 |
| NFR-5.1.5 | Antwortzeit auf Energy-Dashboard-Anfrage | < 100 ms (keine Netzwerkzugriffe) | Zeitmessung |
| NFR-5.1.6 | Keine blockierenden Operationen in der Ereignisschleife von Home Assistant | 0 Warnungen «blocking call» | HA-Log |

### 5.2 Security

| ID | Requirement | Priority |
|----|------------|----------|
| NFR-5.2.1 | Alle Abrufe ausschliesslich über HTTPS mit Zertifikatsprüfung | Must |
| NFR-5.2.2 | Nur Hosts des MeteoSwiss-OGD-Dienstes werden kontaktiert; Download-Links aus dem Katalog werden vor Nutzung auf diesen Host geprüft | Must |
| NFR-5.2.3 | Keine Übertragung von Benutzer- oder Anlagendaten an Dritte | Must |
| NFR-5.2.4 | Antwortgrössen werden begrenzt (Katalog 5 MB, Datei gemäss NFR-5.1.4) | Must |

### 5.3 Reliability & Availability

| ID | Requirement | Target |
|----|------------|--------|
| NFR-5.3.1 | Letzte gültige Prognose bleibt bei Ausfall verfügbar | bis 6 h nach letztem Lauf |
| NFR-5.3.2 | Wiederholung bei Fehlern | exponentiell, 1 / 2 / 4 / 8 / 15 min, danach regulärer Rhythmus |
| NFR-5.3.3 | Prognose überlebt Neustart von Home Assistant | Letzter Lauf lokal zwischengespeichert, nach Neustart sofort verfügbar |
| NFR-5.3.4 | Ausfall der OGD-Prognose beeinflusst bestehende Wetterfunktionen nicht | 0 Auswirkungen auf bestehende Entitäten |

### 5.4 Scalability

- Mehrere Konfigurationseinträge (verschiedene PLZ) teilen sich Katalogabfragen; jede Datei wird pro Lauf und Punkt höchstens einmal abgerufen.
- Bis zu 4 PV-Flächen pro Eintrag ohne messbare Mehrlast (Berechnung < 50 ms für 220 Stunden × 4 Flächen).

### 5.5 Maintainability

- **Trennung:** Datenbezug und Parsing in der Client-Bibliothek; Sensorlogik, Ertragsberechnung und Energy-Anbindung in der Integration.
- **Tests:** Unit-Tests für Zeitumrechnung (inkl. Zeitumstellungen), Ertragsberechnung (Referenzwerte), Teilabruf-Suche und Rückfall-Streaming; Testdaten als gekürzte Originaldateien.
- **Logging:** Lauf-ID, Punkt-ID, übertragene Bytes und Dauer je Aktualisierung auf Stufe Debug.
- **Diagnose:** Unterstützung des HA-Diagnose-Downloads mit Punkt, Lauf und Flächenkonfiguration.
- **Quellenangabe:** «Quelle: MeteoSchweiz» als Attribution an allen neuen Entitäten.

---

## 6. System Behavior & Error Handling

### 6.1 State Diagrams

**Zustand des Prognose-Koordinators:**

```mermaid
stateDiagram-v2
    [*] --> Initialisierung
    Initialisierung --> PunktAufgeloest : Punkt gefunden
    Initialisierung --> Fehler : Metadaten nicht lesbar
    PunktAufgeloest --> Laden : Aktualisierung fällig
    Laden --> Aktuell : Lauf vollständig geladen
    Laden --> Veraltet : Abruf fehlgeschlagen, Cache vorhanden
    Laden --> Fehler : Abruf fehlgeschlagen, kein Cache
    Aktuell --> Laden : 15-min-Prüfung findet neuen Lauf
    Veraltet --> Laden : Wiederholung
    Veraltet --> Fehler : Cache älter als 6 h
    Fehler --> Laden : Wiederholung
```

| Zustand | Sensorzustand |
|---------|---------------|
| Aktuell | Werte verfügbar |
| Veraltet | Werte verfügbar, Attribut «veraltet seit» gesetzt |
| Fehler | «nicht verfügbar»; Energy Dashboard erhält «keine Daten» |

### 6.2 Error Handling Matrix

| Code | Bedingung | Meldung an Benutzer | Systemaktion | Schwere |
|------|-----------|---------------------|--------------|---------|
| OGD_001 | Datendienst nicht erreichbar / Zeitüberschreitung | keine (Entität ggf. «nicht verfügbar») | Wiederholung gemäss NFR-5.3.2; Cache verwenden | Warnung |
| OGD_002 | Kein vollständiger Lauf in den letzten 6 h | Reparaturhinweis «MeteoSwiss-Prognose seit über 6 Stunden nicht aktualisiert» | Zustand Fehler; regulär weiter prüfen | Fehler |
| OGD_003 | Punkt in Prognosedatei nicht gefunden | Reparaturhinweis «Prognosepunkt nicht mehr verfügbar — bitte Punkt neu wählen» | Neuauflösung über PLZ einmalig versuchen | Fehler |
| OGD_004 | Punkt-Metadaten nicht lesbar | Einrichtung: «MeteoSwiss-Prognosedaten derzeit nicht erreichbar, bitte später erneut versuchen» | Einrichtung des Prognoseteils verschieben | Fehler |
| OGD_005 | Unerwartetes Dateiformat (Spalten fehlen) | Reparaturhinweis «Unbekanntes Datenformat von MeteoSwiss» | Lauf verwerfen, Cache verwenden, Fehlerdetail protokollieren | Fehler |
| OGD_006 | Teilabruf nicht unterstützt oder Sortierung verletzt | keine | Rückfall auf Streaming, einmalige Warnung im Log | Warnung |
| CFG_001 | Flächenwert ausserhalb Bereich | Feldmeldung, z. B. «Neigung muss zwischen 0 und 90 Grad liegen» | Nicht speichern | Info |
| CFG_002 | Mehr als 4 Flächen | «Maximal 4 PV-Flächen möglich» | Nicht speichern | Info |
| CFG_003 | Flächenname doppelt | «Name bereits vergeben» | Nicht speichern | Info |

### 6.3 Edge Cases & Boundary Conditions

| Szenario | Erwartetes Verhalten |
|----------|---------------------|
| Zeitumstellung März / Oktober | Lokaler Tag mit 23 / 25 Stunden; Summen korrekt; keine doppelten Stunden im Energy Dashboard |
| Lauf um Mitternacht LT enthält vergangene Stunden des Tages nicht mehr | Vergangene Stunden aus vorherigem Lauf übernehmen (BR-3.3.3a) |
| GHI kleiner als DHI (Rundung) | Direktanteil = 0 (BR-3.5.1a) |
| Sonne knapp über dem Horizont | Direktanteil 0 unter 3° Sonnenhöhe (BR-3.5.1b) |
| Neigung 90°, Azimut Nord | Nur Diffus- und Reflexionsanteil, plausibel geringer Ertrag |
| Nebel / Hochnebel im Mittelland, Punkt über Nebelgrenze | Prognose bezieht sich auf PLZ-Zentrum; Abweichung wird dokumentiert, Punktwahl (FR-3.1.2) als Abhilfe |
| PLZ einer Gemeinde mit mehreren Punkten | Niedrigste Punkt-ID (BR-3.1.1a) |
| Home Assistant ohne Internet beim Start | Cache nach NFR-5.3.3; ohne Cache Zustand Fehler, regelmässige Wiederholung |
| Mehrere Einträge mit derselben PLZ | Gemeinsamer Abruf, getrennte Flächen und Energy-Quellen |
| Lauf mit weniger als 220 Stunden | Vorhandene Stunden verwenden; Horizont im Attribut entsprechend kürzer |

### 6.4 Critical Flow Diagrams

**Aktualisierung und selektiver Abruf:**

```mermaid
flowchart TD
    A[Aktualisierung fällig] --> B[Katalog: neuester vollständiger Lauf]
    B --> C{Neuer Lauf?}
    C -->|Nein| Z[Nichts tun]
    C -->|Ja| D[Für jeden Parameter]
    D --> E{Teilabruf möglich?}
    E -->|Ja| F[Gezielte Suche nach Punktzeilen]
    F --> G{Punkt gefunden?}
    G -->|Ja| H[Werte übernehmen]
    G -->|Nein| I[Rückfall Streaming]
    E -->|Nein| I
    I --> J{Punkt gefunden?}
    J -->|Ja| H
    J -->|Nein| K[OGD_003]
    H --> L{Alle Parameter geladen?}
    L -->|Nein| D
    L -->|Ja| M[UTC zu LT, Intervallende zu Stundenbeginn]
    M --> N[Vergangene Stunden aus Cache ergänzen]
    N --> O[PV-Ertrag pro Fläche berechnen]
    O --> P[Sensoren und Energy-Prognose aktualisieren]
    P --> Q[Cache speichern]
```

**Ertragsberechnung pro Stunde und Fläche:**

```mermaid
flowchart TD
    A[GHI, DHI, Stunde, Fläche] --> B[Sonnenstand zur Intervallmitte]
    B --> C{Sonnenhöhe > 0?}
    C -->|Nein| Z[Ertrag 0 Wh]
    C -->|Ja| D[Direkt horizontal = max 0, GHI - DHI]
    D --> E{Sonnenhöhe >= 3 Grad?}
    E -->|Nein| F[Direktanteil 0]
    E -->|Ja| G[Direktanteil auf Modulebene, 0 wenn Sonne hinter Modul]
    F --> H[Diffusanteil isotrop]
    G --> H
    H --> I[Bodenreflexion Albedo 0.2]
    I --> J[POA = Direkt + Diffus + Reflexion]
    J --> K[Ertrag = kWp x POA / 1000 x PR]
    K --> L{Temperaturkorrektur aktiv?}
    L -->|Ja| M[Korrektur mit Lufttemperatur]
    L -->|Nein| N[Begrenzen auf kWp x 1000 Wh]
    M --> N
```

---

## 7. Approval & Sign-Off

### 7.1 Stakeholder Sign-Off

| Name | Rolle | Datum | Status |
|------|-------|-------|--------|
| vistalba | Product Owner / Maintainer | — | Pending |
| — | Reviewer Integration | — | Pending |
| — | Tester (Raspberry Pi) | — | Pending |

### 7.2 Revision History

| Version | Datum | Autor | Änderungen |
|---------|-------|-------|------------|
| 0.1 | 2026-12-05 | Claude Code | Erster Entwurf auf Basis der Datenanalyse OGD-Lokalprognose |
| 0.2 | 2026-12-05 | Claude Code | Kalibrierung als spätere Option (FR-3.6.2), Vorbereitung (FR-3.6.3); Beispielort vereinheitlicht |

---

## 8. Appendices

### Appendix A: Architekturübersicht

```mermaid
graph TB
    subgraph HA[Home Assistant]
        subgraph INT[Integration MeteoSwiss]
            WX[Bestehend: Wetter und Echtzeit]
            CO[Neu: Prognose-Koordinator OGD]
            PV[Neu: Ertragsberechnung]
            SEN[Neu: Strahlungs- und PV-Sensoren]
            EN[Neu: Energy-Prognosequelle]
        end
        ED[Energy Dashboard]
        CACHE[(Lokaler Cache)]
    end
    subgraph LIB[hamsclientfork]
        OLD[Bestehender Client]
        OGD[Neu: OGD-Lokalprognose-Client]
    end
    MS[MeteoSwiss OGD]

    WX --> OLD
    CO --> OGD
    OGD --> MS
    CO --> CACHE
    CO --> SEN
    CO --> PV
    PV --> SEN
    PV --> EN
    EN --> ED
```

### Appendix B: Beobachtete Datencharakteristik (Stichprobe 2026-12-05)

| Merkmal | Beobachtung |
|---------|-------------|
| Läufe | stündlich 00–23 UTC, gruppiert pro UTC-Tag |
| Parameter | 32, darunter GHI, DHI, SSD, Lufttemperatur stündlich |
| Einheiten | GHI und DHI W/m² ganzzahlig; SSD Minuten |
| Punkte | 1118 Stationen, 4071 PLZ-Punkte, 631 Bergpunkte |
| Punkt-ID PLZ | PLZ × 100 + laufende Nummer (z. B. 8005 → 800500) |
| Werte pro Punkt | 220 Stunden |
| Dateigrösse GHI | ca. 30 MB, ca. 1.28 Mio. Zeilen |
| Sortierung | nach Punkttyp, danach Punkt-ID als Text |
| Teilabruf | vom Server unterstützt |
| PLZ 8005, 05.12. | Werte > 0 von 08:00 bis 16:00 UTC (Intervallende), Maximum 268 W/m² bei 12:00 UTC, Tagessumme 1.30 kWh/m² |

### Appendix C: Offene Punkte

1. Bestätigung der Intervallkonvention (Ende) für Lokalprognosen durch MeteoSwiss (Annahme A5).
2. Stabilität von Sortierung und Teilabruf (A2, A3) — ggf. Rückfrage bei MeteoSwiss.
3. Validierung der Ertragsgenauigkeit über mindestens 4 Wochen mit realer Anlage (A4).
4. Maximale Anzahl Flächen (4) bestätigen.

### Appendix D: Referenzdokumente

API-Details der Client-Bibliothek: `API-Spec-hamsclientfork.md` (noch zu erstellen). Persistenter Cache: Format wird in der Implementierung festgelegt, nicht Teil dieses Dokuments.
