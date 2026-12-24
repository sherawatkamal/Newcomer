# tripcalc

A small web service that works out the fuel cost of a car trip.

## Requirements

- Node.js 22 or newer

## Getting started

Install the dependencies:

```sh
npm install
```

Start the service:

```sh
npm run serve
```

Then open http://localhost:8080/cost?km=240&per100=6.5&price=1.80 to get the
cost of a 240 km trip.

## Parameters

- `km`: length of the trip
- `per100`: litres of fuel used per 100 km
- `price`: price of one litre
