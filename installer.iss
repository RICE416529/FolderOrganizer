[Setup]
AppName=文件夹整理器
AppVersion=1.0.0
AppPublisher=rice

DefaultDirName={commonpf}\ObsidianDirectoryBuilder
DefaultGroupName=文件夹整理器
UninstallDisplayIcon={app}\ObsidianDirectoryBuilder.exe
OutputDir=installer_output
OutputBaseFilename=文件夹整理器_安装包
Compression=lzma2
SolidCompression=yes
SetupIconFile=icon.ico
PrivilegesRequired=admin
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "附加选项:"

[Files]
Source: "dist\ObsidianDirectoryBuilder.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\文件夹整理器"; Filename: "{app}\ObsidianDirectoryBuilder.exe"; IconFilename: "{app}\ObsidianDirectoryBuilder.exe"
Name: "{group}\卸载 文件夹整理器"; Filename: "{uninstallexe}"
Name: "{commondesktop}\文件夹整理器"; Filename: "{app}\ObsidianDirectoryBuilder.exe"; IconFilename: "{app}\ObsidianDirectoryBuilder.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ObsidianDirectoryBuilder.exe"; Description: "立即启动"; Flags: nowait postinstall skipifsilent
