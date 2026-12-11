import time
from pathlib import Path
import numpy as np
import pandas as pd
import geopandas as gpd
import requests
import folium
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from tqdm import tqdm
from libpysal.weights import Queen, KNN, attach_islands
from esda.moran import Moran, Moran_Local

# --- CONFIGURATION ---
BASE_DIR = Path(r"C:\Users\elena\Societal Challenge")
CASES_CSV = BASE_DIR / "adresses_huurcommissie_reports.csv"
COORDS_CACHE_CSV = BASE_DIR / "postcode_coords_cache.csv"
CBS_HOUSING_CSV = BASE_DIR / "cbs_buurt_housing_2024.csv"
BUURT_GPKG_CACHE = BASE_DIR / "cbs_buurten_2024.gpkg"

OUT_HTML = BASE_DIR / "lisa_map_buurt.html"
OUT_PNG = BASE_DIR / "lisa_map_buurt.png"
OUT_RESULTS_CSV = BASE_DIR / "lisa_buurt_results.csv"

# Minimum rental homes in a buurt to avoid tiny rural hamlets skewing rates
MIN_RENTAL_DWELLINGS = 30
# Significance threshold for LISA clusters (0.05 is standard)
P_VALUE_THRESHOLD = 0.05

# Optional: Set to e.g. "Den Haag", "Rotterdam", or "Delft" for a city-level LISA, or None for all NL
FILTER_GEMEENTE = None

PDOK_FREE_URL = "https://api.pdok.nl/bzk/locatieserver/search/v3_1/free"


def ensure_valid_buurt_cache(cases_df: pd.DataFrame) -> pd.DataFrame:
    """Loads postcode_coords_cache.csv and fills in any missing postcodes or blank buurtcodes via PDOK type:adres."""
    needed_pcs = set(cases_df["postcode_clean"].dropna().str.strip().str.upper().unique())

    if COORDS_CACHE_CSV.exists():
        cache = pd.read_csv(COORDS_CACHE_CSV, dtype=str)
        cache["postcode_clean"] = cache["postcode_clean"].fillna("").str.strip().str.upper()
        if "buurtcode" not in cache.columns:
            cache["buurtcode"] = ""
        cache["buurtcode"] = cache["buurtcode"].fillna("").str.strip()
    else:
        cache = pd.DataFrame(columns=["postcode_clean", "lat", "lon", "buurtcode", "buurtnaam", "gemeentenaam"])

    valid_pcs = set(cache[cache["buurtcode"].str.startswith("BU")]["postcode_clean"])
    missing_pcs = sorted(needed_pcs - valid_pcs)

    if missing_pcs:
        print(f"Fetching/repairing buurtcode for {len(missing_pcs):,} postcodes via PDOK (type:adres)...")
        repaired_rows = []
        with requests.Session() as session:
            for pc in tqdm(missing_pcs, desc="PDOK Buurt Lookup"):
                params = {
                    "q": f"postcode:{pc}",
                    "fq": "type:adres",
                    "fl": "centroide_ll,buurtcode,buurtnaam,gemeentenaam",
                    "rows": 1,
                }
                try:
                    resp = session.get(PDOK_FREE_URL, params=params, timeout=10)
                    docs = resp.json().get("response", {}).get("docs", [])
                    if docs:
                        d = docs[0]
                        wkt = d.get("centroide_ll", "")
                        lon, lat = (wkt[6:-1].split() if wkt.startswith("POINT(") else (None, None))
                        repaired_rows.append({
                            "postcode_clean": pc,
                            "lat": float(lat) if lat else None,
                            "lon": float(lon) if lon else None,
                            "buurtcode": str(d.get("buurtcode", "")).strip(),
                            "buurtnaam": str(d.get("buurtnaam", "")).strip(),
                            "gemeentenaam": str(d.get("gemeentenaam", "")).strip(),
                        })
                except Exception:
                    pass
                time.sleep(0.015)

        if repaired_rows:
            repaired_df = pd.DataFrame(repaired_rows)
            cache = pd.concat([cache[~cache["postcode_clean"].isin(repaired_df["postcode_clean"])], repaired_df], ignore_index=True)
            cache.to_csv(COORDS_CACHE_CSV, index=False)
            print(f"Updated cache saved -> {COORDS_CACHE_CSV}")

    return cache


import io
import xml.etree.ElementTree as ET
import requests
import geopandas as gpd
from pathlib import Path

def load_cbs_buurt_geometries(cache_path: str = "cbs_buurt_2024.gpkg") -> gpd.GeoDataFrame:
    cache_file = Path(cache_path)
    if cache_file.exists():
        print(f"Loading cached CBS geometries from {cache_file}...")
        return gpd.read_file(cache_file, layer="buurt_gegeneraliseerd")

    # 1. Discover exact GeoPackage URL from PDOK's official Atom feed
    atom_url = "https://service.pdok.nl/cbs/gebiedsindelingen/2024/atom/index.xml"
    gpkg_url = None
    try:
        resp = requests.get(atom_url, timeout=30)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        for link in root.iter("{http://www.w3.org/2005/Atom}link"):
            href = link.attrib.get("href", "")
            if href.endswith(".gpkg"):
                gpkg_url = href
                break
    except Exception as e:
        print(f"Could not parse Atom feed ({e}), trying WFS fallback...")

    if gpkg_url:
        print(f"Downloading GeoPackage from {gpkg_url}...")
        with requests.get(gpkg_url, stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(cache_file, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 1024):
                    f.write(chunk)
        # Check available layers if 'buurt_gegeneraliseerd' differs
        layers = gpd.list_layers(cache_file)["name"].tolist()
        target_layer = next((l for l in layers if "buurt" in l and "gegeneraliseerd" in l), layers[0])
        return gpd.read_file(cache_file, layer=target_layer)

    # 2. Safe paginated WFS fallback (downloads full bytes via requests before pyogrio parses)
    print("Downloading via paginated PDOK WFS (buffered)...")
    wfs_base = "https://service.pdok.nl/cbs/gebiedsindelingen/2024/wfs/v1_0"
    batches = []
    start_index = 0
    count = 1000  # Keep batch size small to avoid server truncation

    while True:
        params = {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeName": "gebiedsindelingen:buurt_gegeneraliseerd",
            "outputFormat": "application/json",
            "srsName": "EPSG:28992",
            "startIndex": start_index,
            "count": count,
        }
        r = requests.get(wfs_base, params=params, timeout=60)
        r.raise_for_status()
        batch = gpd.read_file(io.BytesIO(r.content))
        if batch.empty:
            break
        batches.append(batch)
        print(f"  Fetched {start_index + len(batch)} buurten...")
        if len(batch) < count:
            break
        start_index += count

    gdf = gpd.GeoDataFrame(pd.concat(batches, ignore_index=True), crs="EPSG:28992")
    gdf.to_file(cache_file, layer="buurt_gegeneraliseerd", driver="GPKG")
    return gdf


def main():
    # 1. Load parsed Huurcommissie cases and join valid buurtcodes
    cases = pd.read_csv(CASES_CSV, dtype=str)
    cases = cases[cases["status"] == "parsed"].copy()
    cases["postcode_clean"] = cases["postcode_clean"].fillna("").str.strip().str.upper()

    coords = ensure_valid_buurt_cache(cases)[["postcode_clean", "buurtcode"]].drop_duplicates()
    cases_with_buurt = cases.merge(coords, on="postcode_clean", how="inner")
    cases_with_buurt["buurtcode"] = cases_with_buurt["buurtcode"].fillna("").str.strip()

    buurt_counts = (
        cases_with_buurt[cases_with_buurt["buurtcode"].str.startswith("BU")]
        .groupby("buurtcode", as_index=False)
        .agg(case_count=("filename", "count"))
    )
    print(f"Aggregated {buurt_counts['case_count'].sum():,} cases across {len(buurt_counts):,} active neighborhoods.")

    if buurt_counts.empty:
        raise RuntimeError("No cases matched a valid CBS buurtcode. Check postcode_clean values in huurcommissie_locations.csv.")

    # 2. Load CBS rental housing stock per buurtcode
    cbs = pd.read_csv(CBS_HOUSING_CSV, dtype={"buurtcode": str})
    cbs["buurtcode"] = cbs["buurtcode"].str.strip()

    if FILTER_GEMEENTE:
        cbs = cbs[cbs["gemeentenaam_cbs"].str.contains(FILTER_GEMEENTE, case=False, na=False)].copy()
        print(f"Filtered to municipality '{FILTER_GEMEENTE}': {len(cbs):,} neighborhoods.")

    # 3. Load polygons and merge CBS + case counts (left join keeps 0-case neighborhoods!)
    gdf = load_cbs_buurt_geometries()

    if "statcode" in gdf.columns:
        gdf = gdf.rename(columns={"statcode": "buurtcode"})

    gdf["buurtcode"] = gdf["buurtcode"].astype(str).str.strip()
    cbs["buurtcode"] = cbs["buurtcode"].astype(str).str.strip()

    gdf = gdf[["buurtcode", "geometry"]].merge(cbs, on="buurtcode", how="inner")
    gdf = gdf.merge(buurt_counts, on="buurtcode", how="left")
    gdf["case_count"] = gdf["case_count"].fillna(0)

    # Filter out neighborhoods with missing/tiny rental stock so rates are statistically valid
    gdf = gdf[gdf["est_rental_dwellings"] >= MIN_RENTAL_DWELLINGS].copy().reset_index(drop=True)

    # Compute rate: cases per 1,000 rental homes
    gdf["cases_per_1000_rental"] = (gdf["case_count"] / gdf["est_rental_dwellings"]) * 1000.0
    print(f"Running LISA on {len(gdf):,} neighborhoods with >= {MIN_RENTAL_DWELLINGS} rental dwellings...")

    # 4. Build Spatial Weights Matrix (Queen contiguity + attach islands via 1-nearest neighbor)
    w_queen = Queen.from_dataframe(gdf, use_index=False)
    if w_queen.islands:
        print(f"Attaching {len(w_queen.islands)} island neighborhoods via 1-nearest neighbor...")
        w_knn = KNN.from_dataframe(gdf, k=1)
        w = attach_islands(w_queen, w_knn)
    else:
        w = w_queen
    w.transform = "r"

    # 5. Global Moran's I & Local Moran's I (LISA)
    y = gdf["cases_per_1000_rental"].values
    global_moran = Moran(y, w, permutations=999)
    print(f"\nGlobal Moran's I = {global_moran.I:.4f} (p-value = {global_moran.p_sim:.4f})")

    lisa = Moran_Local(y, w, permutations=999, seed=42)
    gdf["local_I"] = lisa.Is
    gdf["p_sim"] = lisa.p_sim
    gdf["quadrant"] = lisa.q  # 1=HH, 2=LH, 3=LL, 4=HL

    sig = gdf["p_sim"] < P_VALUE_THRESHOLD
    cluster_labels = np.full(len(gdf), "Not Significant", dtype=object)
    cluster_labels[sig & (gdf["quadrant"] == 1)] = "High-High (Hotspot)"
    cluster_labels[sig & (gdf["quadrant"] == 3)] = "Low-Low (Coldspot)"
    cluster_labels[sig & (gdf["quadrant"] == 2)] = "Low-High (Low Outlier)"
    cluster_labels[sig & (gdf["quadrant"] == 4)] = "High-Low (High Outlier)"
    gdf["lisa_cluster"] = cluster_labels

    print("\n--- LISA Cluster Breakdown (p < 0.05) ---")
    print(gdf["lisa_cluster"].value_counts().to_string())

    # Save tabular results for econometric/regression follow-up
    gdf.drop(columns=["geometry"]).to_csv(OUT_RESULTS_CSV, index=False)
    print(f"\nSaved LISA metrics table -> {OUT_RESULTS_CSV}")

    # 6. Export Static High-Res PNG Map (ready for slides)
    color_map = {
        "High-High (Hotspot)": "#d7191c",
        "Low-Low (Coldspot)": "#2c7bb6",
        "High-Low (High Outlier)": "#fdae61",
        "Low-High (Low Outlier)": "#abd9e9",
        "Not Significant": "#e5e5e5",
    }

    fig, ax = plt.subplots(1, 1, figsize=(10, 12), dpi=300)
    for label in [
        "Not Significant",
        "Low-High (Low Outlier)",
        "High-Low (High Outlier)",
        "Low-Low (Coldspot)",
        "High-High (Hotspot)",
    ]:
        subset = gdf[gdf["lisa_cluster"] == label]
        if not subset.empty:
            subset.plot(
                ax=ax,
                color=color_map[label],
                edgecolor="#ffffff" if FILTER_GEMEENTE else "none",
                linewidth=0.3 if FILTER_GEMEENTE else 0,
            )

    legend_handles = [Patch(facecolor=c, edgecolor="#999999", label=lbl) for lbl, c in color_map.items()]
    ax.legend(handles=legend_handles, loc="upper left", frameon=True, title="LISA Clusters (p < 0.05)")
    title_area = FILTER_GEMEENTE if FILTER_GEMEENTE else "Netherlands"
    ax.set_title(
        f"LISA Cluster Map: Huurcommissie Cases per 1,000 Rental Homes ({title_area})\n"
        f"Global Moran's I = {global_moran.I:.3f} (p = {global_moran.p_sim:.3f})",
        fontsize=12,
        pad=12,
    )
    ax.set_axis_off()
    plt.tight_layout()
    plt.savefig(OUT_PNG, dpi=300)
    plt.close()
    print(f"Saved static slide PNG -> {OUT_PNG}")

    # 7. Export Interactive Folium HTML Map
    gdf_wgs84 = gdf.to_crs(epsg=4326)
    center_lat = gdf_wgs84.geometry.centroid.y.mean()
    center_lon = gdf_wgs84.geometry.centroid.x.mean()
    zoom = 12 if FILTER_GEMEENTE else 8

    m = folium.Map(location=[center_lat, center_lon], zoom_start=zoom, tiles="CartoDB positron")

    tooltip_fields = [
        "buurtnaam_cbs",
        "gemeentenaam_cbs",
        "lisa_cluster",
        "case_count",
        "est_rental_dwellings",
        "cases_per_1000_rental",
        "pct_private_rental",
        "pct_social_housing",
    ]
    tooltip_aliases = [
        "Buurt:",
        "Gemeente:",
        "LISA Cluster:",
        "Cases:",
        "Est. Rental Homes:",
        "Cases / 1,000 Rental:",
        "% Private Rental:",
        "% Social Housing:",
    ]

    folium.GeoJson(
        gdf_wgs84[tooltip_fields + ["buurtcode", "p_sim", "geometry"]],
        style_function=lambda feature: {
            "fillColor": color_map.get(feature["properties"]["lisa_cluster"], "#e5e5e5"),
            "color": "#666666" if feature["properties"]["lisa_cluster"] != "Not Significant" else "#cccccc",
            "weight": 0.6 if feature["properties"]["lisa_cluster"] != "Not Significant" else 0.15,
            "fillOpacity": 0.78 if feature["properties"]["lisa_cluster"] != "Not Significant" else 0.45,
        },
        tooltip=folium.GeoJsonTooltip(
            fields=tooltip_fields,
            aliases=tooltip_aliases,
            localize=True,
        ),
    ).add_to(m)

    m.save(str(OUT_HTML))
    print(f"Saved interactive LISA map -> {OUT_HTML}")


if __name__ == "__main__":
    main()