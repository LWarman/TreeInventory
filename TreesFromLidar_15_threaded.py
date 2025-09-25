##Updated retry loop and area calculation updated

import os
import zipfile
import tempfile
import shutil
import glob
import subprocess
import gc
from concurrent.futures import ThreadPoolExecutor, as_completed
import time
import threading
from datetime import datetime
from qgis.PyQt.QtWidgets import QFileDialog
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsVectorLayer,
    QgsProperty,
    QgsVectorFileWriter,
    QgsCoordinateTransformContext,
    QgsField,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsGeometry,
    QgsFeature,
)
from qgis.PyQt.QtCore import QVariant

# Set CRS
crs = QgsCoordinateReferenceSystem("EPSG:27700")
QgsProject.instance().setCrs(crs)
starttime=datetime.now()
endtime=()

def overwrite_prj_file(shp_path):
    prj_content = """PROJCS["OSGB 1936 / British National Grid",
    GEOGCS["OSGB 1936",
        DATUM["OSGB_1936",
            SPHEROID["Airy 1830",6377563.396,299.3249646,
                AUTHORITY["EPSG","7001"]],
            TOWGS84[375,-111,431,0,0,0,0],
            AUTHORITY["EPSG","6277"]],
        PRIMEM["Greenwich",0,
            AUTHORITY["EPSG","8901"]],
        UNIT["degree",0.0174532925199433,
            AUTHORITY["EPSG","9122"]],
        AUTHORITY["EPSG","4277"]],
    PROJECTION["Transverse_Mercator"],
    PARAMETER["latitude_of_origin",49],
    PARAMETER["central_meridian",-2],
    PARAMETER["scale_factor",0.9996012717],
    PARAMETER["false_easting",400000],
    PARAMETER["false_northing",-100000],
    UNIT["metre",1,
        AUTHORITY["EPSG","9001"]],
    AXIS["Easting",EAST],
    AXIS["Northing",NORTH],
    AUTHORITY["EPSG","27700"]]"""
    prj_path = os.path.splitext(shp_path)[0] + ".prj"
    with open(prj_path, "w") as f:
        f.write(prj_content)

def get_folder(title="Select Folder"):
    return QFileDialog.getExistingDirectory(None, title, "")

print(f"Launching at {time.strftime('%H:%M:%S')}", flush=True)

# Step 1: Select folders
input_folder = get_folder("Select Top-Level Folder (Containing DTM/DSM & OS Subfolder)")
output_folder = os.path.join(input_folder, "output")
os.makedirs(output_folder, exist_ok=True)

# Step 2: Prepare OS MasterMap data
print("Locating and processing OS MasterMap data...")
mastermap_folder = os.path.join(input_folder, "OS")
if not os.path.isdir(mastermap_folder):
    raise Exception(f"Expected MasterMap folder not found at: {mastermap_folder}")

mastermap_temp = tempfile.TemporaryDirectory()
mastermap_temp_path = os.path.join(mastermap_temp.name, "unzipped")
os.makedirs(mastermap_temp_path, exist_ok=True)

for file in os.listdir(mastermap_folder):
    if file.endswith(".zip"):
        zip_path = os.path.join(mastermap_folder, file)
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            zip_ref.extractall(mastermap_temp_path)
            print(f"Unzipped {file}")

# Load known layers
layer_names = {
    "bld_fts_building.gpkg": "bld_fts_building",
    "str_fts_structure.gpkg": "str_fts_structure",
    "trn_fts_roadtrackorpath.gpkg": "trn_fts_roadtrackorpath"
}
polygon_layers = []

for root, _, files in os.walk(mastermap_temp_path):
    for f in files:
        f_lower = f.lower()
        if f_lower in layer_names:
            uri = os.path.join(root, f) + "|layername=" + layer_names[f_lower]
            layer = QgsVectorLayer(uri, layer_names[f_lower], "ogr")

            if layer.isValid():
                # Apply filtering only for the new transport layer
                if "trn_fts_roadtrackorpath" in f_lower:
                    expr = "\"physicallevel\" = 'Level 1'"
                    filtered_output_path = os.path.join(mastermap_temp_path, "filtered_roadtrackorpath.gpkg")

                    processing.run("native:extractbyexpression", {
                        'INPUT': layer,
                        'EXPRESSION': expr,
                        'OUTPUT': filtered_output_path
                    })

                    filtered_layer = QgsVectorLayer(filtered_output_path, "filtered_roadtrackorpath", "ogr")
                    if filtered_layer.isValid():
                        polygon_layers.append(filtered_layer)
                        print(f"✔️ Filtered and added {f_lower}", flush=True)
                    else:
                        print(f"❌ Filtered layer invalid: {f_lower}", flush=True)
                else:
                    polygon_layers.append(layer)
                    print(f"✔️ Added {f_lower}", flush=True)


# Merge and buffer
merged_mastermap_path = os.path.join(mastermap_temp_path, "merged_mastermap.gpkg")
buffered_mastermap_path = os.path.join(mastermap_temp_path, "buffered_mastermap.gpkg")

print("merging..", flush=True)

import processing
processing.run("native:mergevectorlayers", {
    "LAYERS": polygon_layers,
    "CRS": None,
    "OUTPUT": merged_mastermap_path
})

print("buffering..", flush=True)

processing.run("native:buffer", {
    "INPUT": merged_mastermap_path,
    "DISTANCE": 2,
    "SEGMENTS": 5,
    "END_CAP_STYLE": 0,
    "JOIN_STYLE": 0,
    "MITER_LIMIT": 2,
    "DISSOLVE": False,
    'CRS': crs,
    "OUTPUT": buffered_mastermap_path
})

print("merged and buffered - onto the LiDAR", flush=True)

# Step 3: Match DTM/DSM pairs
lidar_folder = os.path.join(input_folder, "LiDARDownload")
dtm_files = {}
dsm_files = {}

for file in os.listdir(lidar_folder):
    if file.endswith(".tif"):
        full_path = os.path.join(lidar_folder, file)
        if "_DTM_" in file:
            grid_ref = file.split("_")[0]
            dtm_files[grid_ref] = full_path
        elif "_FZ_DSM_" in file:
            grid_ref = file.split("_")[0]
            dsm_files[grid_ref] = full_path

dtm_list = []
dsm_list = []
grid_refs = []

for grid_ref in dtm_files:
    if grid_ref in dsm_files:
        dtm_list.append(dtm_files[grid_ref])
        dsm_list.append(dsm_files[grid_ref])
        grid_refs.append(grid_ref)

matched_pairs = [
    (
        os.path.normpath(dtm_path),
        os.path.normpath(dsm_path),
        grid_ref,
        os.path.normpath(buffered_mastermap_path),
        os.path.normpath(output_folder)
    )
    for dtm_path, dsm_path, grid_ref in zip(dtm_list, dsm_list, grid_refs)
]

print(f"Found {len(matched_pairs)} matched DTM/DSM pairs.")

# Step 4: Run tile processes in parallel
print("\nRunning up to 4 tile processes concurrently...", flush=True)

STATUS_FILE = os.path.join(output_folder, "tile_status", "completed_tiles.txt")
os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
open(STATUS_FILE, "a").close()  # Ensure file exists
QGIS_PROCESS_PATH = r"C:\Program Files\QGIS 3.28.15\bin\qgis_process-qgis-ltr.bat"
properties_shp = "C:\\Users\\LucyWarman\\Desktop\\testdata\\LiDAR\\Kew_LiDAR\\properties\\Kew_Highway.shp"
gridref_to_paths = {grid_ref: (dtm, dsm) for dtm, dsm, grid_ref, _, _ in matched_pairs}
#temp_dir_to_delete = os.path.join(output_folder, "temp")

def read_completed_tiles():
    if os.path.exists(STATUS_FILE):
        with open(STATUS_FILE, "r") as f:
            return set(line.strip()[:6] for line in f.readlines())
    return set()

running = []
index = 0
total = len(matched_pairs)
DELAY_BETWEEN_STARTS = 12  # seconds
MAX_WORKERS = 6
tile_launch_times = {}

while index < total:
    completed = read_completed_tiles()


    in_progress = index - len(completed)
    if in_progress < MAX_WORKERS:
        args = matched_pairs[index]
        dtm, dsm, grid_ref, mastermap, output = args

        if grid_ref in completed:
            print(f"{grid_ref} ⏭ Already completed", flush=True)
        else:
#            temp_path_process = os.path.join(output_folder, "temp", grid_ref)
#            os.makedirs(temp_path_process, exist_ok=True)
            time.sleep(DELAY_BETWEEN_STARTS)
            print(f"{grid_ref} ▶️ Launching at {time.strftime('%H:%M:%S')}", flush=True)
            subprocess.Popen([
                QGIS_PROCESS_PATH,
                "run",
                "script:Process_Tile",
                "--",
                f"DTM={dtm}",
                f"DSM={dsm}",
                f"GRID_REF={grid_ref}",
                f"MASTERMAP={mastermap}",
                f"PROPERTIES={properties_shp}",
                f"OUTPUT_FOLDER={output}",
#                f"TEMP_PATH={temp_path_process}"
            ])
            # Just after you call subprocess.Popen([...])
            tile_launch_times[grid_ref] = datetime.now()

        index += 1

## ✅ Wait for all tiles to complete
#print("\n⏳ Monitoring tile progress with per-tile retry timeout...", flush=True)
#

expected_tiles = set(grid_refs)
MAX_RETRIES = 1
TILE_TIMEOUT_MINUTES = 30
RETRY_DELAY = 20  # seconds between retry launches
check_interval = 10  # seconds between status checks

# Track retries
tile_retry_counts = {grid_ref: 0 for grid_ref in expected_tiles}

while True:
    completed = read_completed_tiles()  # Already completed tiles
    remaining = expected_tiles - completed  # Tiles that are not completed yet

    if not remaining:
        print("✅ All tile processes completed.", flush=True)
        break  # All tiles are completed, exit the loop

    current_time = datetime.now()
    to_retry = []  # Tiles that need to be retried

    for grid_ref in sorted(remaining):
        # Skip if the tile has already been successfully completed
        if grid_ref in completed:
            print(f"{grid_ref} ⏭ Already completed", flush=True)
            continue  # Skip to next tile

        # Check if the tile has been launched and if it should be retried
        launch_time = tile_launch_times.get(grid_ref, None)
        if launch_time:
            elapsed_minutes = (current_time - launch_time).total_seconds() / 60
            if elapsed_minutes > TILE_TIMEOUT_MINUTES and tile_retry_counts[grid_ref] < MAX_RETRIES:
                print(f"🔁 Timeout for {grid_ref} (⏱️ {int(elapsed_minutes)} mins). Retrying...", flush=True)
                to_retry.append(grid_ref)
                tile_retry_counts[grid_ref] += 1
            elif tile_retry_counts[grid_ref] >= MAX_RETRIES:
                print(f"❌ {grid_ref} permanently failed after {MAX_RETRIES} retries.", flush=True)
                with open(STATUS_FILE, "a") as f:
                    f.write(f"{grid_ref} ▶️ failed afer retry: {datetime.now().replace(microsecond=0)}\n")

    # Retry tiles that timed out
    for grid_ref in to_retry:
        # Ensure the tile is not already in completed tiles before retrying
        if grid_ref in completed:
            print(f"{grid_ref} already completed; skipping retry.", flush=True)
            continue  # Skip retry if tile has already been marked completed

        dtm, dsm = gridref_to_paths[grid_ref]

        # ⏳ Wait for a free slot before retrying
        while True:
            completed = read_completed_tiles()
            in_progress = expected_tiles - completed

            if len(in_progress) < MAX_WORKERS:
                break  # There is space to launch the retry

            print(f"⏳ Waiting for available slot to retry {grid_ref}...", flush=True)
            time.sleep(10)

        # Retry the process for the tile
        print(f"{grid_ref} 🔁 Launching retry at {time.strftime('%H:%M:%S')}", flush=True)
        subprocess.Popen([  # Launch the retry process
            QGIS_PROCESS_PATH,
            "run",
            "script:Process_Tile",
            "--",
            f"DTM={dtm}",
            f"DSM={dsm}",
            f"GRID_REF={grid_ref}",
            f"MASTERMAP={buffered_mastermap_path}",
            f"PROPERTIES={properties_shp}",
            f"OUTPUT_FOLDER={output_folder}",
        ])
        tile_launch_times[grid_ref] = datetime.now()
        time.sleep(RETRY_DELAY)

    # Feedback loop
    still_remaining = expected_tiles - read_completed_tiles()
    time.sleep(check_interval)  # Wait before checking status again

# Final check
final_remaining = expected_tiles - read_completed_tiles()
if final_remaining:
    print(f"\n⚠️ The following tiles failed after {MAX_RETRIES + 1} total attempts: {', '.join(sorted(final_remaining))}", flush=True)
else:
    print("✅ All tiles successfully completed after retries.", flush=True)

print("\nMerging all per-tile filtered trees...", flush=True)

# Find all *_trees_matched_filtered.shp in the output folder
filtered_tiles = glob.glob(os.path.join(output_folder, "*_trees_matched_filtered.shp"))

if not filtered_tiles:
    raise Exception("❌ No filtered tile shapefiles found to merge.")

# Load each file as a QgsVectorLayer
layers = []
for tile in filtered_tiles:
    layer = QgsVectorLayer(tile, "layer", "ogr")
    if layer.isValid():
        layers.append(tile)  # Use file paths for merging
    else:
        print(f"❌ Invalid layer: {tile}")

# Check if we have any valid layers
if not layers:
    raise Exception("❌ No valid layers to merge.")

# Print the number of valid layers
print(f"✔️ {len(layers)} valid layers found for merging.")

# Create merged output path
merged_output = os.path.join(output_folder, "all_trees_merge.shp")

# Run the merge algorithm
try:
    processing.run("native:mergevectorlayers", {
        "LAYERS": layers,  # Pass the list of file paths
        "CRS": None,       # You can specify the CRS if necessary, or leave as None
        "OUTPUT": merged_output
    })
    print(f"✅ Merged into: {merged_output}", flush=True)
    overwrite_prj_file(merged_output)  # Ensure the .prj file is overwritten for CRS
except Exception as e:
    print(f"❌ Error during merging: {str(e)}")


# Step 5: Add geometry columns (including area) to the merged shapefile
output_with_geometry = os.path.join(output_folder, "all_filtered_trees_with_geometry.shp")

try:
    processing.run("qgis:exportaddgeometrycolumns", {
        'INPUT': merged_output,
        'CALC_METHOD': 0,  # Calculate area and other geometry properties
        'OUTPUT': output_with_geometry
    })
    print(f"✅ Geometry columns (including area) added. Output saved to: {output_with_geometry}", flush=True)
except Exception as e:
    print(f"❌ Error adding geometry columns: {str(e)}")



# Creating centroids (use the new output with geometry)
print("Creating centroids...", flush=True)
centroids_output = os.path.join(output_folder, "final_centroids.shp")
processing.run("native:centroids", {
    'INPUT': output_with_geometry,  # Use output with geometry
    'ALL_PARTS': False,
    'OUTPUT': centroids_output
})

# Creating strike zones (use the new output with geometry)
print("Creating strike zones...", flush=True)
import tempfile
temp_path = tempfile.mkdtemp()
filtered_centroids = os.path.join(temp_path, "filtered_centroids.shp")
processing.run("qgis:extractbyexpression", {
    'INPUT': centroids_output,
    'EXPRESSION': '"area" < 300',  # Filter centroids with area < 300
    'OUTPUT': filtered_centroids
})

strikezones_output = os.path.join(output_folder, "final_strike_zones.shp")
processing.run("native:buffer", {
    "INPUT": filtered_centroids,
    "SEGMENTS": 5,
    'DISTANCE': QgsProperty.fromExpression('"_max"'),
    "END_CAP_STYLE": 0,
    "JOIN_STYLE": 0,
    "MITER_LIMIT": 2,
    "DISSOLVE": False,
    'CRS': crs,
    "OUTPUT": strikezones_output
})
overwrite_prj_file(strikezones_output)

# ✅ Forcefully release any locked layers
QgsProject.instance().removeAllMapLayers()
gc.collect()
layer = None
time.sleep(5)

# Clean up temporary directories
temp_root = tempfile.gettempdir()
for folder in os.listdir(temp_root):
    full_path = os.path.join(temp_root, folder)
    if os.path.isdir(full_path) and folder.startswith("tmp") and len(folder) == 11:
        try:
            shutil.rmtree(full_path)
            print(f"Deleted {full_path}", flush=True)
        except Exception as e:
            print(f"Could not delete {full_path}: {e}", flush=True)

####################### delete merged_output
if os.path.exists(merged_output):
    os.remove(merged_output)
    print(f"✅ Deleted {merged_output}")
else:
    print(f"❌ {merged_output} does not exist.")

# Completion timing
endtime = datetime.now()
timetaken = endtime - starttime
days = timetaken.days
total_seconds = timetaken.seconds
hours = total_seconds // 3600
minutes = (total_seconds % 3600) // 60
seconds = total_seconds % 60

# Format as DD:HH:MM:SS
timeMessage = "{:02d}:{:02d}:{:02d}:{:02d}".format(days, hours, minutes, seconds)

print("\nAll processing complete!", flush=True)
print("⏱️ Time taken:", timeMessage, flush=True)
