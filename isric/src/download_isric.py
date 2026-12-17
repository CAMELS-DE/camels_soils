import os
import math
import tempfile

import geopandas as gpd
import rasterio
from rasterio.windows import Window, from_bounds


def download_isric_data(catchments: gpd.GeoDataFrame):
    """
    Download cropped SoilGrids VRTs with their nodata values to `/in/isric`.
    """
    variables = ["sand", "silt", "clay", "bdod", "cfvo", "soc"]
    depths = ["0-5cm", "5-15cm", "15-30cm", "30-60cm", "60-100cm", "100-200cm"]

    orig_min_x, orig_min_y, orig_max_x, orig_max_y = catchments.total_bounds
    if not all(math.isfinite(value) for value in catchments.total_bounds):
        raise ValueError("Catchment bounds must be finite.")

    buffer_width, buffer_height = (orig_max_x - orig_min_x) * 0.1, (orig_max_y - orig_min_y) * 0.1
    bounds = (
        orig_min_x - buffer_width, orig_min_y - buffer_height,
        orig_max_x + buffer_width, orig_max_y + buffer_height,
    )
    required_bounds = (orig_min_x, orig_min_y, orig_max_x, orig_max_y)

    for variable in variables:
        for depth in depths:
            layer = f"{variable}_{depth}_mean"
            url = f"https://files.isric.org/soilgrids/latest/data/{variable}/{layer}.vrt"
            path = f"/in/isric/{variable}/{layer}.tiff"
            download_soilgrids_layer(url, path, bounds, required_bounds)


def download_soilgrids_layer(url, path, bounds, required_bounds):
    if os.path.exists(path):
        with rasterio.open(path) as existing:
            if (existing.tags().get("SOILGRIDS_VRT") == url
                    and existing.nodata is not None and existing.nodata != 0
                    and contains_bounds(existing.bounds, required_bounds)):
                print(f"Keeping cached raster {path}")
                return

    os.makedirs(os.path.dirname(path), exist_ok=True)
    print(f"Downloading {url} to {path}")
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open(url) as source:
            if source.nodata is None or source.nodata == 0:
                raise ValueError(f"SoilGrids source has no usable nodata value: {url}")
            if source.crs is None or not contains_bounds(source.bounds, required_bounds):
                raise ValueError(f"SoilGrids source has no CRS or does not cover catchments: {url}")

            cropped_bounds = (
                max(bounds[0], source.bounds.left), max(bounds[1], source.bounds.bottom),
                min(bounds[2], source.bounds.right), min(bounds[3], source.bounds.top),
            )
            window = from_bounds(*cropped_bounds, transform=source.transform)
            col_off, row_off = math.floor(window.col_off), math.floor(window.row_off)
            col_end = min(source.width, math.ceil(window.col_off + window.width))
            row_end = min(source.height, math.ceil(window.row_off + window.height))
            window = Window(col_off, row_off, col_end - col_off, row_end - row_off)
            profile = source.profile.copy()
            profile.update(
                driver="GTiff", width=window.width, height=window.height,
                transform=source.window_transform(window), compress="deflate",
                tiled=True, blockxsize=256, blockysize=256,
            )

            # Keep the old raster intact until the replacement is fully written.
            with tempfile.TemporaryDirectory(prefix=".soilgrids-", dir=os.path.dirname(path)) as tmpdir:
                tmp_path = os.path.join(tmpdir, "layer.tiff")
                with rasterio.open(tmp_path, "w", **profile) as output:
                    output.update_tags(SOILGRIDS_VRT=url)
                    for _, block in output.block_windows(1):
                        source_block = Window(
                            window.col_off + block.col_off, window.row_off + block.row_off,
                            block.width, block.height,
                        )
                        output.write(source.read(1, window=source_block), 1, window=block)
                os.replace(tmp_path, path)


def contains_bounds(outer, inner):
    return (outer.left <= inner[0] and outer.bottom <= inner[1]
            and outer.right >= inner[2] and outer.top >= inner[3])


if __name__ == "__main__":
    from json2args.data import get_data_paths

    # get data paths
    data_paths = get_data_paths()

    # read catchments
    catchments = gpd.read_file(data_paths["catchments"])

    # transform catchments to the crs of the ISRIC data
    crs_isric = 'PROJCS["Interrupted_Goode_Homolosine",GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],PRIMEM["Greenwich",0],UNIT["Degree",0.0174532925199433]],PROJECTION["Interrupted_Goode_Homolosine"],UNIT["metre",1,AUTHORITY["EPSG","9001"]],AXIS["Easting",EAST],AXIS["Northing",NORTH]]'
    catchments = catchments.to_crs(crs_isric)

    # download ISRIC data
    download_isric_data(catchments)

    # set permissions
    os.system("chmod -R 777 /in/isric")