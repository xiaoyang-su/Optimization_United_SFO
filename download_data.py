from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, is_zipfile

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
BTS = "https://www.transtats.bts.gov"
SOURCES = {
    "t100_domestic_2025_07.csv": ("Nv4+Pn44vr45", "GEE", "7"),
    "p52_2025_q3.csv": ("Nv4+Pn44vr4+Sv0n0pvny", "FMK", "3"),
}


def download(name, settings):
    database, table, period = settings
    url = f"{BTS}/DL_SelectFields.aspx?QO_fu146_anzr={database}&gnoyr_VQ={table}"
    with requests.Session() as session:
        response = session.get(url, timeout=30)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, "html.parser")
        form = soup.select_one("form:has(input[name=__VIEWSTATE])")
        fields = {x["name"]: x.get("value", "on") for x in form.select("input[name]")
                  if x.get("type") == "hidden" or
                  (x.get("type") == "checkbox" and not x["name"].startswith("chk"))}
        for key, value in {"cboGeography": "All", "cboYear": "2025", "cboPeriod": period}.items():
            select = form.select_one(f"select[name={key}]")
            if select:
                options = [o.get("value", o.get_text(strip=True)) for o in select.select("option")]
                print(name, key, options[:16], flush=True)
                if value not in options:
                    value = next((o for o in options if o.isdigit() and value.isdigit()
                                  and int(o) == int(value)), value)
                if value not in options:
                    raise ValueError(f"{key}: {value} absent from {options}")
                fields[key] = value
        fields.update(btnDownload="Download", chkDownloadZip="on")
        response = session.post(response.url, data=fields, headers={"Referer": response.url}, timeout=120)
        response.raise_for_status()
    archive = BytesIO(response.content)
    if not is_zipfile(archive):
        raise ValueError(f"{name}: BTS response is not a ZIP ({response.url}, {len(response.content)} bytes)")
    with ZipFile(archive) as zipped:
        member = max((item for item in zipped.infolist() if item.filename.lower().endswith(".csv")
                      and "documentation" not in item.filename.lower()), key=lambda item: item.file_size)
        (ROOT / "data").mkdir(exist_ok=True)
        (ROOT / "data" / name).write_bytes(zipped.read(member))
        print(name, member.filename, member.file_size, flush=True)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda item: download(*item), SOURCES.items()))
