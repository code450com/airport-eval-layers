@ECHO OFF
REM This script pulls data from the NOAA *_DGD.txt file named in the call of converter.bat, one line at a time, skipping the first 12 lines (headers)
REM The bottom line reads the most recent format, earlier lines are for previous versions of the files
REM FOR /F "skip=12 tokens=1-3,23-30" %%A IN (2019Q1_DGD.txt) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K Ap--------------------------
REM FOR /F "skip=12 tokens=1-3,23-30 delims=+- " %%A IN (%1) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K Ap-------------------------- 
REM FOR /F "skip=12 tokens=1-3,23-30 delims=+- " %%A IN (%1) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K 999999999999999999999999999999
REM FOR /F "skip=12 tokens=1-3,23-30" %%A IN (new_data.txt) DO @echo %%A%%B%%C %%D %%E %%F %%G %%H %%I %%J %%K 999999999999999999999999999999
REM above line will successfully read *_DGD.TXT 
REM 2020 10 02     6  2 2 2 2 2 2 1 1    19  2 2 2 6 4 3 2 1     9  2 3 2 3 3 2 2 2
REM
REM KC 20241206 CHANGED TO READ TAB formatted kp data from potsdam WDC site
FOR /F "tokens=1-9" %%A IN (new_data.txt) DO @echo 20%%A %%B %%C %%D %%E %%F %%G %%H %%I 999999999999999999999999999999
