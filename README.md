# Palveluiden tila

Yksi mobiiliystävällinen näkymä, joka näyttää palveluiden häiriötilanteen (Toimii / Häiriö / Ei tietoa).

Nyt seurataan:
- Anthropic Claude (status.claude.com)
- Microsoft 365 (status.cloud.microsoft)
- Elisan laajakaista, postinumero 33960 (Elisan häiriötiedotteet, joissa mainitaan Pirkkala)
- Elenian sähköverkko, Pirkkala (Elenian katkokartta: viat ja käynnissä olevat huoltokatkot)
- Fingridin kantaverkko (sähköjärjestelmän tila, avoin data 209)
- Telian matkapuhelinverkko (Telian meneillään olevat häiriötiedotteet, jotka koskevat mobiiliverkkoa)
- Nordean ja Bank Norwegianin verkkopankit (kirjautumissivu vastaa; Nordealta myös huoltokatkot)
- Tieliikenne Tampereen kaupunkiseudulla (Fintrafficin Digitraffic-liikennetiedotteet valtion teillä)
- Nysse (ITS Factoryn GTFS-RT-häiriötiedotteet)

## Miten se toimii

GitHub Actions ajaa `scripts/fetch_status.py`:n noin 10 minuutin välein. Skripti hakee tilat, kirjoittaa `site/status.json`-tiedoston ja julkaisee `site/`-kansion GitHub Pagesiin. Sivu lataa tiedot uudelleen 5 minuutin välein.

## Uuden palvelun lisääminen

Lisää rivi `services.json`-tiedostoon. Esimerkkejä:

```json
{ "id": "github", "name": "GitHub", "type": "statuspage", "url": "https://www.githubstatus.com" }
{ "id": "yahoo", "name": "Yahoo Finance", "type": "http", "url": "https://finance.yahoo.com" }
```

Tyypit:
- `statuspage`: palvelu, jolla on Atlassian Statuspage -tilasivu (moni palvelu käyttää tätä).
- `http`: tarkistaa vain, että sivu vastaa.
- `m365`, `elisa`, `elenia`, `fingrid`, `telia`, `nordea`, `digitraffic`, `nysse`: näille palveluille tehdyt omat tarkistukset.

## Huomioita

- Microsoftin, Elisan, Elenian ja Telian tietolähteet eivät ole virallisesti dokumentoituja, joten ne voivat muuttua. Silloin kortti näyttää "Ei tietoa".
- GitHub pysäyttää ajastetut ajot julkisessa repossa, jos repoon ei ole tehty muutoksia 60 päivään. Ajon saa takaisin päälle Actions-välilehdeltä.
