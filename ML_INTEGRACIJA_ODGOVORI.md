# FirstAId / MediSight – odgovori na analizu ML integracije

**Datum:** 10.12.2026.  
**Osnova:** `ML_INTEGRACIJA_ANALIZA.md`, `ML_CONTRACT_v2_DRAFT.md` i prva verzija ML komponente.  
**Status:** predlog dogovora za V2; izmene API-ja, verzije paketa i merenja performansi još nisu završeni.

Slažem se sa predloženim razdvajanjem prognoziranja i optimizacije. Prva verzija ML komponente namerno je razvijana i testirana nezavisno od backend-a. Sada treba uskladiti interfejse, a ne ponovo implementirati algoritme.

## 1. Ko implementira V2 endpoint-e i do kada?

Predlažem da ja implementiram oba endpoint-a na ML strani, a vi prilagodite backend, Pydantic šeme, čuvanje prognoza i prihvatanje preporuka. Prioritet je integracija pre finalne demonstracije; tačan termin završetka ne bih unapred garantovala bez zajedničkog testa.

- `/ml/forecast` V2: poziva `calibrate_resource()` kada postoje potrebni planski parametri; vraća dnevne i kumulativne predikcije, safety stock, reorder point, parametre kalibracije i upozorenja.
- `/ml/optimize` V2: koristi već izračunate prognoze primaoca i donora, trenutno stanje zaliha i politiku; poziva postojeće algoritme za rizik, preraspodelu i nabavku.

Potrebno je izdvojiti optimizacioni deo iz `engine.py`, jer sadašnji `analyze_resource()` ponovo izvršava kalibraciju i za primaoca i za donore. V2 optimize ne treba da izvršava Chronos niti backtesting. Postojeću lokalnu funkciju možemo zadržati za standalone demonstraciju.

Faza 0 sa pravim V1 forecasting-om i mock optimizacijom je prihvatljiva kao rezervni plan, uz vidljivu oznaku simuliranih preporuka.

## 2. Fiksne verzije u requirements.txt

Da. Treba upisati stvarno instalirane i testirane verzije `torch`, `chronos-forecasting`, `transformers`, `numpy`, `fastapi`, `pydantic`, `uvicorn` i, za evaluaciju/vizuelizaciju, `matplotlib`; `pytest` za testove. Ostale zavisnosti zaključati prema okruženju.

Verzije iz lokalnog virtuelnog okruženja mogu da se izlistaju komandom:

```powershell
python -m pip freeze
```

Za preciznu proveru glavnih paketa:

```powershell
python -m pip show torch chronos-forecasting transformers numpy fastapi pydantic uvicorn matplotlib
```

Docker treba da koristi kompatibilan Linux CPU build PyTorch-a i istu proverenu verziju Pythona. Windows `pip freeze` nije nužno prenosiv na Linux, pa treba testirati instalaciju u čistom Docker okruženju. Ne bih upisivala nasumične brojeve verzija bez provere. Upozorenje za `torch_dtype` takođe treba ukloniti prelaskom na `dtype` ako ga potvrđena kombinacija biblioteka podržava.

## 3. Paralelna podrška za V1 i V2

Da, predlažem da `/ml/forecast` prihvata `schema_version: "1.0"` i `"2.0"` tokom prelaska, sa zasebnom validacijom i formatom odgovora za svaku verziju. V1 ostaje u sadašnjem podržanom opsegu (DAILY, najmanje 28 uzastopnih dana, horizonti 1–30), a ne dobija automatski podršku za WEEKLY ili kratku istoriju.

`/ml/optimize` implementiram za V2; dok V1 optimizacija nije implementirana na ML strani, backend može koristiti eksplicitno označen mock. Prebacivanje na V2 preko `ML_SCHEMA_VERSION` tek kada su obe strane spremne. Nepodržana verzija ili format daje 422.

## 4. Konvencija za rok trajanja

Prihvatam vašu postojeću konvenciju: **datum isteka je poslednji upotrebljivi dan**. Serija sa `expiry_date = 2026-12-12` u modelu je raspoloživa do kraja 12.12, a uklanja se 13.12. Ovo je zajednička softverska konvencija za datumsku preciznost MVP-a, ne pravilo koje zamenjuje stvarnu oznaku roka ili uslove čuvanja.

U ML kodu treba promeniti poređenja `expiry <= date` u `expiry < date` u simulatoru i Digital Twin-u. U transferu prilagoditi proveru tako da je serija sa rokom jednakim poslednjem danu horizonta prihvatljiva po ovoj konvenciji. Ažurirati FEFO testove i očekivane rezultate. V2 draft takođe treba izmeniti, jer trenutno definiše suprotnu konvenciju.

## 5. Zakasnele otvorene isporuke

Da, šaljite ih uz oznaku `overdue: true` (ili dogovoreni status); zadržati `expected_date`, `quantity` i `delivery_id`. ML će dodatno proveriti datum, ne samo oznaku.

Ako je isporuka i dalje otvorena i `expected_date <= as_of_date`, neću je računati kao raspoloživu niti automatski pretpostaviti novi datum dolaska. Vratiću upozorenje sa identifikatorom isporuke. Ako se dobije potvrđen novi budući datum, backend ga ažurira i isporuka ponovo može ući u simulaciju. Primljene i otkazane isporuke ne ulaze u očekivane dolaske.

Ovo važi i za donorske lokacije. Backend može prikazati postojeći alert za kašnjenje; ML ne treba da duplira isti alert.

## 6. Planski lead time i trenutne ponude

Najkraći rok iz trenutnih ponuda može poslužiti samo kao **privremeni, eksplicitno označen demo parametar**, uz potvrdu korisnika da je realno ostvariv. Nije dobar opšti podrazumevani rok: optimističan je, a ML više ne bira dobavljača. Može dovesti do prekasnog naručivanja ako korisnik odabere drugog dobavljača.

Preferiram institucionalno zadat planski rok ili konzervativnu procenu na osnovu istorijskih vremena nabavke. Ako privremeno koristimo ponude, sačuvati poreklo roka (npr. `SUPPLIER_OFFER_ESTIMATE`) i upozorenje. Pri odabiru dobavljača sa dužim rokom potrebno je revidirati preporuku.

Ako je lead time nepoznat, dozvoliti običnu prognozu, ali ne generisati preciznu preporuku za nabavku bez validnog plana. V2 podržava 1–30 dana; za duge rokove treba označiti skraćen period pokrivanja i ograničenja horizonta.

## 7. Planska politika i podrazumevane vrednosti

Predlažem politiku po paru **resurs–lokacija**, uz mogućnost nasleđivanja politike na nivou resursa. Isti lek može imati različitu važnost, rezervu i vreme nabavke u različitim odeljenjima.

| Parametar | Predlog za MVP |
|---|---|
| `criticality` | Eksplicitno zadati; MEDIUM je prihvatljiv samo kao označena demo vrednost |
| `minimum_required_stock` | Eksplicitno zadati prema politici ustanove; ne pretpostaviti 0 kada podatak nedostaje |
| `coverage_days` | 7 dana kao početna podesiva demo politika |
| `tracks_expiry` | Prema tipu resursa i načinu evidencije; ne podrazumevati false za lekove |
| `lead_time_days` | Eksplicitno zadati ili preuzeti potvrđenu plansku procenu |

LOW/MEDIUM/HIGH/CRITICAL koriste ilustrativne ciljne nivoe 90/95/99/99,9%. To nisu potvrđeni medicinski standardi niti garantovani ostvareni nivoi dostupnosti. U realnom sistemu politiku određuje ustanova. Za seed podatke možemo unapred definisati različite validne politike i jasno ih označiti kao sintetičke.

## 8. Oprema

Višekratnu opremu ne šaljite ovom ML planeru u redovnom toku. Ona zahteva predviđanje zauzetosti, dostupnog kapaciteta, održavanja i trajanja korišćenja, a ne potrošnje jedinica.

Ako ipak stigne nepodržan V2 zahtev za višekratnu opremu, servis treba da vrati 422. Potrošni medicinski materijal, lekovi i reagensi ostaju u opsegu. Za krv je moguće razmatrati predikciju potrošnje po konkretnoj komponenti i jedinici, ali ne aktivirati automatske preporuke za transfer bez posebne kliničke i transportne validacije.

## 9. Ko generiše alert pri URGENT_REVIEW i nestašici?

ML detektuje predviđene rizike i vraća strukturisane `alerts` prema dogovorenom enum-u, a backend je odgovoran za njihovo čuvanje, deduplikaciju, prikaz i životni ciklus.

- `PREDICTED_SHORTAGE`: kada simulacija predviđa nezadovoljenu potražnju; navesti datum, količinu i lokaciju.
- Kada `URGENT_REVIEW` znači da redovna nabavka stiže prekasno za predviđenu nestašicu, vratiti odgovarajući alert i upozorenje za hitnu ljudsku procenu, čak i ako nema izvodljive preporuke.
- Ako postoji samo pad ispod rezerve, bez predviđene nestašice, vratiti precizno upozorenje u `metadata.warnings`; ne nazivati ga nestašicom. Backend može imati zaseban alert za taj slučaj ako ga dogovorimo.

Zadržavamo postojeće backend alerte za istek, kašnjenje i trenutno niske zalihe. Prazne preporuke uz upozorenje su validan rezultat, različit od situacije bez rizika.

## 10. Vreme kalibracije i učitavanje modela

Nemam uporediva izmerena vremena za 90 i 180 dana na ciljnom CPU-u. Lokalni testovi su prošli, ali to ne potvrđuje da je timeout od 30 s dovoljan. Broj poziva modela zavisi od lead time-a i dužine istorije. Za lead time od četiri dana, uz sadašnji limit od 30 prozora:

| Istorija | Backtesting prozori | Kalibracioni uzorci za safety stock | Ukupno poziva modela |
|---|---:|---:|---:|
| 90 dana | 15 | 8 | 16 |
| 180 dana | 30 | 15 | 31 |

Da, model može da se učita pri pokretanju FastAPI servisa (lifespan), uz postojeći cache. Readiness treba da potvrdi da je model učitan. Za demo je razumno koristiti jedan ML worker kako ne bismo nepotrebno duplirali model u memoriji.

Predlog za merenje iz ML direktorijuma, sa aktivnim venv-om:

```python
import numpy as np
from time import perf_counter
from forecasting.chronos_model import load_model
from decision_engine.calibration import calibrate_resource

start = perf_counter()
load_model()
print('Model load:', perf_counter() - start)

rng = np.random.default_rng(42)
for n in (90, 180):
    days = np.arange(n)
    history = np.maximum(0, 15 + 0.04 * days
                         + 3 * np.sin(2 * np.pi * days / 7)
                         + rng.normal(0, 1.5, n)).round()
    for run in range(3):
        start = perf_counter()
        result = calibrate_resource(history, 4, 10, 'HIGH')
        print(n, run + 1, round(perf_counter() - start, 2),
              result['backtesting_windows'])
```

Meriti i kompletan HTTP zahtev, prvi hladni start i ponovljene pozive u Docker-u. Timeout odrediti na osnovu merenja; privremeno ga možemo povećati za demo uz kontrolisano izvršavanje. Backend jutarnji posao treba da radi u dva prolaza (prognoze, zatim optimize), a `/ml/optimize` ne treba da radi inferenciju.

## 11. Chronos-Bolt-Tiny u Docker image-u

Da, model je objavljen pod Apache-2.0 licencom, koja dozvoljava redistribuciju uz poštovanje uslova licence. U image treba uključiti kopiju licence, sačuvati primenljive autorske napomene i NOTICE ako postoji, te označiti eventualne izmene. Proveriti i licence ostalih upakovanih zavisnosti.

Predlažem da fiksiramo Hugging Face reviziju modela, preuzmemo težine pri izgradnji image-a i učitavamo ih lokalno pri startu, bez mrežnog pristupa. Procenu veličine image-a potvrditi stvarnom izgradnjom.

Izvori: [model i licenca](https://huggingface.co/amazon/chronos-bolt-tiny), [Apache License 2.0, odeljak 4](https://www.apache.org/licenses/LICENSE-2.0).

## 12. Format serija u transferu

Prihvatam `expected_impact.batches = [{batch_id, quantity}]`. Interni algoritam trenutno koristi `available_quantity` za izdvojeni deo serije; u API adapteru mapiraću ga u `quantity`.

```json
{
  "recommendation_type": "TRANSFER",
  "resource_id": 12,
  "source_location_id": 2,
  "destination_location_id": 1,
  "supplier_id": null,
  "suggested_quantity": 20,
  "expected_impact": {
    "batches": [
      {"batch_id": 20, "quantity": 20}
    ],
    "donor_remains_safe": true
  }
}
```

Ovo je skraćeni primer, ne potpuni V2 odgovor. Za resurse sa serijama zbir prenetih količina mora odgovarati `suggested_quantity`. Backend na potvrdi ponovo proverava seriju, raspoloživost, rok, lokaciju i dozvole. Ako se prihvata samo deo kombinovanog plana, ostale akcije treba revalidirati ili preračunati. Istodnevni transfer je planska pretpostavka MVP-a.

## 13. RuntimeError i HTTP 422

Da, za očekivane slučajeve kada zahtev nije obradiv zbog nevalidnih ili nedovoljnih podataka koristiću namenski `ValueError`/domain exception i mapiranje na HTTP 422. Ne treba svaki `RuntimeError` pretvoriti u 422, jer bi to sakrilo stvarne programske greške.

Ako su podaci validni, ali nema izvodljive akcije zbog poslovnih ograničenja ili kašnjenja, preferiram HTTP 200 sa praznim preporukama, upozorenjem i odgovarajućim alertom, umesto greške ili izmišljene nabavke. Neočekivana interna greška ostaje 500; backend prema svom ugovoru prijavljuje neispravan upstream odgovor kao 502.

## 14. CATEGORY i prognoza za celu organizaciju

Da, kao **forecast-only** funkcionalnost za dnevne aditivne serije potrošnje sa homogenim jedinicama i smislenom agregacijom. Chronos prima numeričku vremensku seriju i nije vezan za pojedinačni resurs ili lokaciju.

Backend vrši agregaciju bez dupliranja internih transfera kao potrošnje. `resource_id: null` uz CATEGORY i `location_id: null` za celu organizaciju mogu ostati podržani. Ne izračunavamo sigurnosnu zalihu za agregat bez posebne validne politike niti izdajemo preporuku za nabavku kategorije. Ako su jedinice mešane ili serija nije potrošnja, zahtev nije podržan (422). Optimizacija ostaje vezana za jedan konkretan resurs i destinaciju.

## 15. Potrebna dužina istorije

Slažem se sa seed-om od **najmanje 180 završenih dana po paru resurs–lokacija**, idealno i više ako su podaci dostupni. Minimum za običnu prognozu ostaje 28 uzastopnih završenih dana.

Sadašnja kalibracija koristi najviše 30 nepreklapajućih prozora dužine lead time-a. Prva polovina služi za izbor alpha, druga za procenu kumulativnih grešaka i safety stock. Ako druga polovina ima manje od 10 uzoraka, koristi se institucionalni minimum i vraća `limited_data: true`.

Za četiri dana lead time-a, 90 dana daje osam uzoraka i fallback, a 180 dana daje 15 uzoraka i omogućava empirijsku rezervu. To nije univerzalno za svaki lead time: kod dužih rokova i 180 dana može biti nedovoljno. Minimum od 10 uzoraka omogućava računanje kvantila, ali ne dokazuje pouzdanost visokih nivoa usluge. Sa sadašnjim limitom od 30 prozora i najviše 15 kalibracionih uzoraka, oznaka `limited_data` će praktično ostati prisutna za sve naše ciljne nivoe. Ne treba je uklanjati radi demonstracije.

## Dodatna usklađivanja pre integracije

- **Vremenski presek:** istorija i stanje zaliha moraju biti sa istog završenog dana (za jutarnji run: juče, po lokalnom vremenu ustanove). `forecast_date = as_of_date + 1 dan`. Ne mešati delimičnu današnju potrošnju i jučerašnju prognozu sa neusklađenim snapshot-om. Za optimizaciju zahtevati isti cutoff ili jasno definisano osvežavanje.
- **Mešane zalihe:** za `tracks_expiry=true` ne možemo pretpostaviti da količina bez serije ima neograničen rok. Backend treba da obezbedi kompletne serije, uključujući evidentirane istekle nerezervisane količine ako su u `available_stock`, ili eksplicitno izdvoji nepoznate/neupotrebljive količine iz planiranja uz upozorenje. Za nedosledan snapshot primaoca vratiti 422, a nevalidnog donora preskočiti. Za resurse bez praćenja roka dozvoljena je zbirna zaliha.
- **Dobavljači:** `supplier_id: null` za ML preporuku PURCHASE; korisnik bira dobavljača pri prihvatanju. ML ne kreira narudžbine, ne menja zalihe i ne tvrdi da je isporuka potvrđena.
- **Preraspodela:** backend šalje već izračunate i vremenski usklađene prognoze donora, njihove rezerve, serije i isporuke. Pre integracije uskladiti horizont deficita primaoca sa periodom koji pokriva nabavka; trenutna dva algoritma ne koriste uvek isti period.
- **Granice predikcije:** kumulativni lower/upper ostaju null dok ne uvedemo validnu kumulativnu kalibraciju. Dnevni kvantili ne sabiraju se kao kumulativni kvantili.
- **Oznake:** realno izvršen model/algoritam nije mock, čak i kada su ulazi sintetički. Poreklo podataka i hipotetički efekti označavaju se odvojeno. Prolazak lokalnih testova nije dokaz kliničke pouzdanosti niti stvarnih ušteda.

## Predložena podela posla i redosled

| ML strana (osoba 2) | Backend strana |
|---|---|
| Fiksne verzije zavisnosti i modela | Dockerfile/compose i proverena offline izgradnja |
| V1/V2 forecast i V2 optimize | V1/V2 šeme, mock/HTTP klijent i validacija |
| Refaktorisanje optimizacije bez ponovne inferencije | `forecast_runs`, dnevne prognoze, kalibracija i planske politike |
| Usklađivanje isteka, overdue i mešanih serija | Ispravan cutoff, snapshot i donor podaci |
| Strukturisana upozorenja i mapiranje grešaka | Čuvanje i prikaz alerta; izbor dobavljača pri potvrdi |
| Pytest i merenje vremena | Seed 180+ dana i jutarnji run u dva prolaza |

Zajednički: prvo usaglasiti JSON primere i ažurirati V2 draft, zatim proveriti obe šeme i HTTP integraciju. Prioritetni testovi: validna prognoza, nedovoljna istorija, nepoznata politika, nesveža prognoza, bez rizika, hitna nabavka, zakasnela isporuka, istek na granični datum, transfer + nabavka, nevalidan donor, izbor dobavljača i potvrda da samo generisanje preporuke ne menja stock/ledger. Ako V2 nije spreman na obe strane, zadržati V1 forecasting i jasno označen mock za optimize.

**Napomena o statusu:** ovo su predloženi odgovori i odluke za integraciju. Ne predstavljaju već implementirane izmene. Tačne verzije lokalnih paketa, vremena izvršavanja i konačna kompatibilnost sa backend šemama ostaju za proveru u zajedničkom okruženju.
