# Building PhotoShelf C++ (Qt6) on Windows

## 1. Prerequisites
1. **Visual Studio 2022** (Community or Build Tools) with **Desktop development with C++** workload.
2. **CMake** (3.21+): `winget install Kitware.CMake`
3. **Qt 6.7+ (MSVC 2019/2022 64-bit)** via the Qt Online Installer (or `vcpkg install qtbase`).
4. *(Optional, for AI modules later)* **OpenCV 4**: `vcpkg install opencv4[dnn]`

## 2. Configure & Build (PowerShell)
Replace `C:\Qt\6.8.0\msvc2022_64` with your installed Qt6 path:

```powershell
cd PhotoShelf_Cpp
cmake -B build -G "Visual Studio 17 2022" -A x64 -DCMAKE_PREFIX_PATH="C:\Qt\6.8.0\msvc2022_64"
cmake --build build --config Release
```

## 3. Deploy Qt DLLs (makes it portable)
```powershell
C:\Qt\6.8.0\msvc2022_64\bin\windeployqt.exe build\Release\PhotoShelf.exe
```

## 4. Run Against Your Existing Library
By default, `PhotoShelf.exe` reads `Documents\PhotoShelf_Data\photoshelf.db` (100% compatible with Python v58):
```powershell
.\build\Release\PhotoShelf.exe
```
Or point to a custom data folder:
```powershell
.\build\Release\PhotoShelf.exe --data-dir "G:\PhotoShelf_Data"
```
