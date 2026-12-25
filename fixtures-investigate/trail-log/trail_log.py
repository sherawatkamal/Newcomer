import csv
import sys
from datetime import date

from dateutil.relativedelta import relativedelta
from tabulate import tabulate


def rows(path, today):
    with open(path, newline="") as file:
        for hike in csv.DictReader(file):
            ago = relativedelta(today, date.fromisoformat(hike["date"]))
            yield hike["name"], f"{ago.years} years, {ago.months} months"


if __name__ == "__main__":
    print(tabulate(rows(sys.argv[1], date(2025, 1, 1)), headers=["Hike", "Ago"]))
