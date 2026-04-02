; Inno Setup script for YouTube Transcript Downloader

[Setup]
AppName=YouTube Transcript Downloader
AppVersion=0.1.0
AppPublisher=Your Name
DefaultDirName={autopf}\YouTube Transcript Downloader
DefaultGroupName=YouTube Transcript Downloader
UninstallDisplayIcon={app}\YouTube Transcript Downloader.exe
OutputBaseFilename=YouTubeTranscriptDownloader-Setup
SetupIconFile=icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "dist\YouTube Transcript Downloader.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\YouTube Transcript Downloader"; Filename: "{app}\YouTube Transcript Downloader.exe"
Name: "{group}\Uninstall YouTube Transcript Downloader"; Filename: "{uninstallexe}"
Name: "{autodesktop}\YouTube Transcript Downloader"; Filename: "{app}\YouTube Transcript Downloader.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"
