##TreeExtraction=group
##Process_Tile=script
##DTM=file
##DSM=file
##GRID_REF=string
##MASTERMAP=vector
##PROPERTIES=vector
##OUTPUT_FOLDER=folder


import os
import tempfile
import shutil
import processing
import glob
import gc
from qgis.core import (
    QgsProject,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsCoordinateReferenceSystem,
    QgsProcessingParameterRasterLayer,
    QgsProcessingParameterVectorLayer,
    QgsProcessingParameterString,
    QgsProcessingParameterFolderDestination,
    QgsCoordinateTransformContext,
    QgsVectorFileWriter,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsFeature,
    QgsGeometry,
    QgsRectangle,
)
from qgis.PyQt.QtCore import QVariant
from qgis.core import QgsProperty
from filelock import FileLock
from datetime import datetime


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



def run_tile_process(dtm_path, dsm_path, grid_ref, buffered_mastermap_path, properties_shp, output_folder):
    print(f"\nProcessing {grid_ref}")
    
    crs = QgsCoordinateReferenceSystem("EPSG:27700")
    
    temp_dir = tempfile.TemporaryDirectory()
    temp_path = temp_dir.name

    dtm_copy_path = os.path.join(temp_path, f"{grid_ref}_dtm.tif")
    shutil.copy(dtm_path, dtm_copy_path)

    fd, diff_output = tempfile.mkstemp(suffix=".tif", dir=temp_path)
    os.close(fd)
    
#    input_folder = os.path.dirname(dtm_path)
#    boundary_folder = os.path.join(input_folder, "boundary")
#    boundary_vector=glob.glob(os.path.join(boundary_folder,"*.shp"))[0]
    boundary_vector = "C:/Users/LucyWarman/Desktop/testdata/LiDAR/Cambs_LiDAR/boundary/CambsBoundary_Dissolved.shp"
    
    diff_output = os.path.join(temp_path, f"{grid_ref}_diff.tif")
    processing.run("gdal:rastercalculator", {
        'INPUT_A': dsm_path, 'BAND_A': 1,
        'INPUT_B': dtm_path, 'BAND_B': 1,
        'FORMULA': 'A - B',
        'NO_DATA': None,
        'RTYPE': 5,
        'OPTIONS': '',
        'EXTRA': '',
        'OUTPUT': diff_output
    })


    area_raster_path = os.path.join(temp_path, f"{grid_ref}_clipped.tif")
    processing.run("gdal:cliprasterbymasklayer", {
        'INPUT': diff_output,
        'MASK': boundary_vector,
        'NODATA': 0,
        'ALPHA_BAND': False,
        'CROP_TO_CUTLINE': True,
        'KEEP_RESOLUTION': True,
        'OPTIONS': '',
        'DATA_TYPE': 0,
        'EXTRA': '',
        'OUTPUT': area_raster_path
    })
#

    fd, reclass_output = tempfile.mkstemp(suffix=".tif", dir=temp_path)
    os.close(fd)
    processing.run("gdal:rastercalculator", {
        'INPUT_A': area_raster_path,
        'BAND_A': 1,
        'FORMULA': '(A > 1.2) * A',
        'NO_DATA': None,
        'RTYPE': 5,
        'OPTIONS': '',
        'EXTRA': '',
        'OUTPUT': reclass_output
    })

    raster_layer = QgsRasterLayer(dsm_path, "DSM Raster")
    extent = raster_layer.extent()
    bbox_layer = QgsVectorLayer("Polygon?crs=" + raster_layer.crs().authid(), "Bounding Box", "memory")
    pr = bbox_layer.dataProvider()
    feat = QgsFeature()
    feat.setGeometry(QgsGeometry.fromRect(QgsRectangle(extent)))
    pr.addFeatures([feat])
    bounding_box_path = os.path.join(temp_path, f"{grid_ref}_bounding_box.shp")
    QgsVectorFileWriter.writeAsVectorFormat(bbox_layer, bounding_box_path, "UTF-8", bbox_layer.crs(), "ESRI Shapefile")

    cropped_mastermap_path = os.path.join(temp_path, f"{grid_ref}_cropped_mastermap.gpkg")
    processing.run("native:clip", {
        "INPUT": buffered_mastermap_path,
        "OVERLAY": bounding_box_path,
        "OUTPUT": cropped_mastermap_path
    })

    clip_mask_path = os.path.join(temp_path, f"{grid_ref}_clip_mask.gpkg")
    processing.run("native:symmetricaldifference", {
        "INPUT": bounding_box_path,
        "OVERLAY": cropped_mastermap_path,
        "OUTPUT": clip_mask_path
    })

    clipped_raster_path = os.path.join(temp_path, f"{grid_ref}_clipped.tif")
    processing.run("gdal:cliprasterbymasklayer", {
        'INPUT': reclass_output,
        'MASK': clip_mask_path,
        'NODATA': 0,
        'ALPHA_BAND': False,
        'CROP_TO_CUTLINE': True,
        'KEEP_RESOLUTION': True,
        'OPTIONS': '',
        'DATA_TYPE': 0,
        'EXTRA': '',
        'OUTPUT': clipped_raster_path
    })

    vector_path = os.path.join(temp_path, f"{grid_ref}_vector.gpkg")
    processing.run("gdal:polygonize", {
        "INPUT": clipped_raster_path,
        "BAND": 1,
        "FIELD": "HEIGHT",
        'CRS': crs,
        "OUTPUT": vector_path
    })

    # Path to the output rasterized temporary raster file
    temp_raster_path = os.path.join(temp_dir.name, f"{grid_ref}_temp_raster.tif")
    # Run the rasterize algorithm using gdal:rasterize
    processing.run("gdal:rasterize", {
        'INPUT': vector_path,          # Input vector layer to rasterize
        'FIELD': 'HEIGHT',             # Field to burn into the raster
        'USE_Z': False,
        'UNITS': 1,
        'WIDTH': 1,
        'HEIGHT': 1,
        'NODATA': 0,
        'OPTIONS': '',
        'DATA_TYPE': 5,
        'INIT': None,
        'INVERT': False,
        'EXTRA': '',
        'OUTPUT': temp_raster_path     # Output path for the resulting raster
    })

    dissolved_vector_path = os.path.join(temp_path, f"{grid_ref}_dissolved.gpkg")
    processing.run("gdal:polygonize", {
        "INPUT": temp_raster_path,
        "BAND": 1,
        "FIELD": "HEIGHT",
        'CRS': crs,
        "OUTPUT": dissolved_vector_path
    })

    dissolved_noHoles = os.path.join(temp_path, f"{grid_ref}_noholes.gpkg")
    processing.run("native:deleteholes", {
        'INPUT': dissolved_vector_path,
        'OUTPUT': dissolved_noHoles
    })

    single_part_vector_path = os.path.join(temp_path, f"{grid_ref}_singlepart.gpkg")
    processing.run("qgis:multiparttosingleparts", {
        "INPUT": dissolved_noHoles,
        'CRS': crs,
        "OUTPUT": single_part_vector_path
    })

    tree_vector_path = os.path.join(temp_path, f"{grid_ref}_trees.gpkg")
    processing.run("qgis:extractbyexpression", {
        "INPUT": single_part_vector_path,
        "EXPRESSION": "area($geometry) >= 10",
        'CRS': crs,
        "OUTPUT": tree_vector_path
    })

    inverted_raster_path = os.path.join(temp_path, f"{grid_ref}_inverted.tif")
    processing.run("saga:invertraster", {
        'GRID': clipped_raster_path,
        'INVERSE': inverted_raster_path
    })

    basins_path = os.path.join(temp_path, f"{grid_ref}_basins.gpkg")
    processing.run("saga:basicterrainanalysis", {
        'ELEVATION': inverted_raster_path,
        'SHADE': 'TEMPORARY_OUTPUT',
        'SLOPE': 'TEMPORARY_OUTPUT',
        'ASPECT': 'TEMPORARY_OUTPUT',
        'HCURV': 'TEMPORARY_OUTPUT',
        'VCURV': 'TEMPORARY_OUTPUT',
        'CONVERGENCE': 'TEMPORARY_OUTPUT',
        'SINKS': 'TEMPORARY_OUTPUT',
        'FLOW': 'TEMPORARY_OUTPUT',
        'WETNESS': 'TEMPORARY_OUTPUT',
        'LSFACTOR': 'TEMPORARY_OUTPUT',
        'CHANNELS': 'TEMPORARY_OUTPUT',
        'BASINS': basins_path,
        'CHNL_BASE': 'TEMPORARY_OUTPUT',
        'CHNL_DIST': 'TEMPORARY_OUTPUT',
        'VALL_DEPTH': 'TEMPORARY_OUTPUT',
        'RSP': 'TEMPORARY_OUTPUT',
        'THRESHOLD': 2.5
    })

    basins_noSmallPolys = os.path.join(temp_path, f"{grid_ref}_basins_clean.shp")
    processing.run("qgis:extractbyexpression", {
        "INPUT": basins_path,
        "EXPRESSION": "area($geometry) >= 10",
        'CRS': crs,
        "OUTPUT": basins_noSmallPolys
    })
    overwrite_prj_file(basins_noSmallPolys)

    # Fix invalid geometries before buffering
    fixed_basins = os.path.join(temp_path, f"{grid_ref}_basins_fixed.gpkg")
    processing.run("native:fixgeometries", {
        'INPUT': basins_noSmallPolys,  # or the path to *_basins_clean.gpkg
        'OUTPUT': fixed_basins
    })


    basins_with_heights = os.path.join(temp_path, f"{grid_ref}_basins_heights.shp")
    processing.run("native:zonalstatisticsfb", {
        'INPUT': fixed_basins,
        'INPUT_RASTER': diff_output,
        'RASTER_BAND': 1,
        'COLUMN_PREFIX': '_',
        'STATISTICS': [6],
        'CRS': crs,
        'OUTPUT': basins_with_heights
    })

    extent = QgsVectorLayer(tree_vector_path, "trees", "ogr").extent()
    extent_str = f"{extent.xMinimum()},{extent.xMaximum()},{extent.yMinimum()},{extent.yMaximum()} [EPSG:27700]"
    rasterised_properties = os.path.join(temp_path, f"{grid_ref}_property_raster.tif")
    processing.run("gdal:rasterize", {
        'INPUT': properties_shp,
        'FIELD': 'FID',
        'BURN': 0,
        'USE_Z': False,
        'UNITS': 1,
        'WIDTH': 1,
        'HEIGHT': 1,
        'EXTENT': extent_str,
        'NODATA': 0,
        'OPTIONS': '',
        'DATA_TYPE': 5,
        'INIT': None,
        'INVERT': False,
        'EXTRA': '',
        'OUTPUT': rasterised_properties
    })


###########next step create centroids, then buffer the centroids by _max, and then zonal stats on that, not on the canopy.


    buffered_trees_path = os.path.join(temp_path, f"{grid_ref}_trees_buffered.shp")
    processing.run("native:buffer", {
        'INPUT': basins_with_heights,
        'DISTANCE': QgsProperty.fromExpression('"_max"'),
        'SEGMENTS': 5,
        'END_CAP_STYLE': 0,
        'JOIN_STYLE': 0,
        'MITER_LIMIT': 2,
        'DISSOLVE': False,
        "FIELD": "_max",
        'CRS': crs,
        'OUTPUT': buffered_trees_path
    })
    overwrite_prj_file(buffered_trees_path)
    
    print(f"[{grid_ref}] ✅ Buffer created")

    zonal_stats_buffered = os.path.join(temp_path, f"{grid_ref}_trees_buffered_zstats.shp")
    processing.run("native:zonalstatisticsfb", {
        'INPUT': buffered_trees_path,
        'INPUT_RASTER': rasterised_properties,
        'RASTER_BAND': 1,
        'COLUMN_PREFIX': '_buff',
        'STATISTICS': [6],
        'OUTPUT': zonal_stats_buffered
    })
    overwrite_prj_file(zonal_stats_buffered)

    print(f"[{grid_ref}] ✅ Zonal stats applied")
    
    clean_buffers_path = os.path.join(temp_path, f"{grid_ref}_cleaned_buffers.gpkg")
    processing.run("qgis:extractbyexpression", {
        'INPUT': zonal_stats_buffered,
        'EXPRESSION': '"_buffmax" IS NOT NULL',
        'OUTPUT': clean_buffers_path
    })

    print(f"[{grid_ref}] ✅ Null buffers removed")

    # Load the filtered buffers and tree layers
    clean_buffer_layer = QgsVectorLayer(clean_buffers_path, "filtered_buffers", "ogr")
    tree_layer = QgsVectorLayer(basins_with_heights, "trees", "ogr")
    QgsProject.instance().addMapLayer(clean_buffer_layer, False)

    # Define the output file path for the matched trees
    matched_trees_output = os.path.join(output_folder, f"{grid_ref}_trees_matched_filtered.shp")

    # Run the extract by expression tool
    processing.run("qgis:extractbyexpression", {
        'INPUT': tree_layer,
        'EXPRESSION': 'array_contains(aggregate(\'filtered_buffers\', \'array_agg\', "fid"), "fid")',
        'OUTPUT': matched_trees_output
    })


    # Clean up layers from the project
    QgsProject.instance().removeMapLayer(clean_buffer_layer.id())
    QgsProject.instance().removeMapLayer(tree_layer.id())

    print(f"[{grid_ref}] ✅ Matched back to original trees")



#    final_combined_trees = os.path.join(output_folder, "all_filtered_trees.shp")
#    if not os.path.exists(final_combined_trees)#:
#    
#        options = QgsVectorFileWriter.SaveVectorOptions()
#        options.driverName = "ESRI Shapefile"
#        options.fileEncoding = "UTF-8"
#        QgsVectorFileWriter.writeAsVectorFormatV2(
#            QgsVectorLayer(matched_trees_output, "", "ogr"),
#            final_combined_trees,
#            QgsCoordinateTransformContext(),
#            options
#        )
#        overwrite_prj_file(final_combined_trees)
#    else:
#        append_target = QgsVectorLayer(final_combined_trees, "append", "ogr")
#        if append_target.isValid():
#            append_target.startEditing()
#            append_source = QgsVectorLayer(matched_trees_output, "", "ogr")
#            append_source.setCrs(crs)
#            append_target.dataProvider().addFeatures(append_source.getFeatures())
#            append_target.commitChanges()
#        else:
#            raise Exception(f"Append target layer is not valid: {final_combined_trees}")
    
    print(f"[{grid_ref}] ✅ finished processing tile")
    
    
    
class ProcessTileAlgorithm(QgsProcessingAlgorithm):
    
    crs = QgsCoordinateReferenceSystem("EPSG:27700")
    QgsProject.instance().setCrs(crs)
    
    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterString("DTM", "DTM raster path"))
        self.addParameter(QgsProcessingParameterString("DSM", "DSM raster path"))
        self.addParameter(QgsProcessingParameterString("GRID_REF", "Grid reference"))
        self.addParameter(QgsProcessingParameterString("MASTERMAP", "Buffered MasterMap (path)"))
        self.addParameter(QgsProcessingParameterString("PROPERTIES", "Properties layer (path)"))
        self.addParameter(QgsProcessingParameterFolderDestination("OUTPUT_FOLDER", "Output folder"))


    def processAlgorithm(self, parameters, context, feedback):
        dtm = self.parameterAsString(parameters, "DTM", context)
        dsm = self.parameterAsString(parameters, "DSM", context)
        grid_ref = self.parameterAsString(parameters, "GRID_REF", context)
        mastermap = self.parameterAsString(parameters, "MASTERMAP", context)
        properties = self.parameterAsString(parameters, "PROPERTIES", context)
        output_folder = self.parameterAsString(parameters, "OUTPUT_FOLDER", context)

        print("DTM path received:", dtm)
        print("File exists:", os.path.exists(dtm))

        run_tile_process(dtm, dsm, grid_ref, mastermap, properties, output_folder)

        # ✅ Mark completion safely
        status_file = os.path.join(output_folder, "tile_status", "completed_tiles.txt")
        lock_path = status_file + ".lock"
        os.makedirs(os.path.dirname(status_file), exist_ok=True)

        lock = FileLock(lock_path)

        with lock:
            with open(status_file, "a") as f:
                f.write(f"{grid_ref} ▶️ Completed: {datetime.now().replace(microsecond=0)}\n")

        QgsProject.instance().clear()  # optional but safe  
        QgsProject.instance().removeAllMapLayers()
        gc.collect()

        return {}

    def name(self):
        return "Process_Tile"

    def displayName(self):
        return "Process Tile"

    def group(self):
        return "Custom Scripts"

    def groupId(self):
        return "customscripts"

    def createInstance(self):
        return ProcessTileAlgorithm()
    


def classFactory(iface=None):
    return ProcessTileAlgorithm()