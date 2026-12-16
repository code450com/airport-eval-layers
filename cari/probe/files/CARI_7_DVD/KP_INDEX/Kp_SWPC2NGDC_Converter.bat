@ECHO OFF
REM This script pulls data from the NOAA *_DGD.txt file named in the call of converter.bat, one line at a time, skipping the first 12 lines (headers)
REM The bottom line reads the most recent format, earlier lines are for previous versions of the files
REM FOR /F "skip=12 tokens=1-3,23-30" %%A IN (2019Q1_DGD.txt) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K Ap--------------------------
REM FOR /F "skip=12 tokens=1-3,23-30 delims=+- " %%A IN (%1) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K Ap-------------------------- 
REM FOR /F "skip=12 tokens=1-3,23-30 delims=+- " %%A IN (%1) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K 999999999999999999999999999999
FOR /F "skip=12 tokens=1-3,23-30" %%A IN (new_data.txt) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K 999999999999999999999999999999
