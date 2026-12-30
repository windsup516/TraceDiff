"""A plain Python calculation. No TraceDiff imports. Edit and save while in watch mode."""


def peak_wh(seed):
    # Watt-hours in the busiest hour of a week of minute-level meter readings.
    readings = [(seed + i * 37) % 90 + 45 for i in range(7 * 1440)]
    return max(sum(readings[i : i + 60]) for i in range(len(readings) - 59))


def usage_fee(kwh):
    cents_per_kwh = 50
    return kwh * cents_per_kwh


def demand_fee(peak):
    return max(0, peak - 5000) * 2


def night_rebate(kwh):
    return kwh * 3


def invoice(meters, seed, night_plan=False):
    peak = peak_wh(seed)
    subtotal = sum(usage_fee(kwh) for kwh in meters)
    capacity = demand_fee(peak)
    rebate = night_rebate(sum(meters)) if night_plan else 0
    return {"peak_wh": peak, "price_cents": subtotal + capacity - rebate}


if __name__ == "__main__":
    print(invoice([80, 100, 60], 17))
