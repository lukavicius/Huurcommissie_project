import cbsodata
import pandas as pd
from pathlib import Path

# --- CONFIGURATION ---
TABLE_ID = "85984NED"  # Kerncijfers wijken en buurten 2024
OUTPUT_CBS_CSV = Path(r"C:\Users\elena\Societal Challenge\cbs_buurt_housing_2024.csv")


def find_column_keys(table_id: str, keywords: list[str]) -> dict[str, str]:
    """Looks up exact CBS OData column keys matching target titles."""
    meta = pd.DataFrame(cbsodata.get_meta(table_id, "DataProperties"))
    found = {}
    for kw in keywords:
        matches = meta[meta["Title"].str.contains(kw, case=False, na=False)]
        if not matches.empty:
            row = matches.iloc[0]
            found[kw] = row["Key"]
            print(f"Matched '{kw}' -> Key: {row['Key']} ({row['Title']})")
        else:
            print(f"[WARNING] No column found for '{kw}'")
    return found


def main():
    print(f"Fetching metadata for CBS table {TABLE_ID}...")
    target_keywords = [
        "Codering",
        "Woningvoorraad",
        "Huurwoningen totaal",
        "In bezit woningcorporatie",
        "In bezit overige verhuurders",
        "Gemiddeld gestandaardiseerd inkomen",
        "Huishoudens met een laag inkomen",
    ]
    col_map = find_column_keys(TABLE_ID, target_keywords)

    # Always include region name and municipality name
    select_cols = ["WijkenEnBuurten", "Gemeentenaam_1"] + list(col_map.values())
    # Deduplicate while preserving order
    select_cols = list(dict.fromkeys(select_cols))

    print("\nDownloading neighborhood data from CBS StatLine API...")
    raw_data = cbsodata.get_data(TABLE_ID, select=select_cols)
    df = pd.DataFrame(raw_data)

    # Standardize buurtcode (strip trailing whitespace from CBS codes like "BU05030100  ")
    code_col = col_map["Codering"]
    df["buurtcode"] = df[code_col].astype(str).str.strip()

    # Keep only Buurten ("BU..."), excluding Wijken ("WK...") and Gemeenten ("GM...")
    df_buurt = df[df["buurtcode"].str.startswith("BU")].copy()

    # Rename key columns to clean English/Dutch analysis names
    rename_dict = {
        "WijkenEnBuurten": "buurtnaam_cbs",
        "Gemeentenaam_1": "gemeentenaam_cbs",
        col_map["Woningvoorraad"]: "total_dwellings",
        col_map["Huurwoningen totaal"]: "pct_rental_total",
        col_map["In bezit woningcorporatie"]: "pct_social_housing",
        col_map["In bezit overige verhuurders"]: "pct_private_rental",
    }
    if "Gemiddeld gestandaardiseerd inkomen" in col_map:
        rename_dict[col_map["Gemiddeld gestandaardiseerd inkomen"]] = "median_std_income_k"
    if "Huishoudens met een laag inkomen" in col_map:
        rename_dict[col_map["Huishoudens met een laag inkomen"]] = "pct_low_income_hh"

    df_buurt = df_buurt.rename(columns=rename_dict)

    # Convert numeric columns cleanly (CBS uses None/NaN when suppressed for tiny buurten)
    num_cols = [
        "total_dwellings",
        "pct_rental_total",
        "pct_social_housing",
        "pct_private_rental",
    ]
    for c in num_cols:
        if c in df_buurt.columns:
            df_buurt[c] = pd.to_numeric(df_buurt[c], errors="coerce")

    # Calculate estimated absolute number of rental homes per neighborhood
    df_buurt["est_rental_dwellings"] = (
        df_buurt["total_dwellings"] * (df_buurt["pct_rental_total"] / 100.0)
    ).round(0)

    df_buurt["est_social_dwellings"] = (
        df_buurt["total_dwellings"] * (df_buurt["pct_social_housing"] / 100.0)
    ).round(0)

    df_buurt["est_private_rental_dwellings"] = (
        df_buurt["total_dwellings"] * (df_buurt["pct_private_rental"] / 100.0)
    ).round(0)

    # Keep clean output columns
    keep_cols = [
        "buurtcode",
        "buurtnaam_cbs",
        "gemeentenaam_cbs",
        "total_dwellings",
        "pct_rental_total",
        "pct_social_housing",
        "pct_private_rental",
        "est_rental_dwellings",
        "est_social_dwellings",
        "est_private_rental_dwellings",
    ] + [c for c in ["median_std_income_k", "pct_low_income_hh"] if c in df_buurt.columns]

    df_final = df_buurt[keep_cols]
    df_final.to_csv(OUTPUT_CBS_CSV, index=False)

    print(f"\nSaved {len(df_final):,} neighborhoods to {OUTPUT_CBS_CSV}")
    print(df_final.head(10).to_string(index=False))


if __name__ == "__main__":
    main()