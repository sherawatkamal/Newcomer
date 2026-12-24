import express from "express";

const app = express();

app.get("/cost", (request, response) => {
  const [km, per100, price] = ["km", "per100", "price"].map((name) => Number(request.query[name]));
  if (![km, per100, price].every((value) => value > 0)) {
    response.status(400).json({ error: "km, per100 and price must be positive numbers" });
    return;
  }
  const litres = (km * per100) / 100;
  response.json({ litres, cost: Number((litres * price).toFixed(2)) });
});

app.listen(8080, () => console.log("Listening on http://localhost:8080"));
