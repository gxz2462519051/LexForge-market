param([switch]$SelfTest)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework
[xml]$layout = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" Title="LexForge  ·  安装助手" Width="560" Height="550" MinWidth="490" MinHeight="510" WindowStartupLocation="CenterScreen" Background="#F4F7FA" FontFamily="Microsoft YaHei UI" FontSize="14" Foreground="#18324A">
<DockPanel Margin="28">
<StackPanel DockPanel.Dock="Top">
<TextBlock FontSize="25" FontWeight="SemiBold">LexForge   /   中文法律插件市场</TextBlock>
<TextBlock Margin="0,8,0,18">0.5.0 Beta 1　·　仅当前 Windows 用户</TextBlock>
<ComboBox Name="Target" SelectedIndex="0" Padding="10"><ComboBoxItem>Codex</ComboBoxItem><ComboBoxItem>Antigravity</ComboBoxItem></ComboBox>
<ComboBox Name="Mode" SelectedIndex="0" Margin="0,10" Padding="10"><ComboBoxItem>检查安装环境</ComboBoxItem><ComboBoxItem>全新安装</ComboBoxItem><ComboBoxItem>升级或修复</ComboBoxItem><ComboBoxItem>卸载并保留备份</ComboBoxItem></ComboBox>
<TextBlock Name="Info" TextWrapping="Wrap" MinHeight="52"/>
<Button Name="Run" Background="#193953" Foreground="White" Height="42" Margin="0,8,0,14">执行所选操作</Button>
</StackPanel>
<TextBox Name="Log" IsReadOnly="True" TextWrapping="Wrap" Padding="12" VerticalScrollBarVisibility="Auto" BorderThickness="0">建议先检查环境。安装需要 uv 和 Python 3.12。操作前请退出宿主并备份数据。</TextBox>
</DockPanel></Window>
'@
$window = [Windows.Markup.XamlReader]::Load([System.Xml.XmlNodeReader]::new($layout))
foreach ($key in 'Run','Target','Mode','Info','Log') {
    Set-Variable -Name "ui$key" -Value $window.FindName($key)
}
function Update-LexInfo {
    $location = @('~/.zh-assist/zh-assist-market','~/.gemini/config/plugins/cn-plugin-market')[$uiTarget.SelectedIndex]
    $hint = @('仅读取环境与安装状态','联网下载依赖，已有目录会停止安装','联网重建运行环境，旧版本留在本地备份目录','将安装目录移入本地备份，保留环境和设置')[$uiMode.SelectedIndex]
    $uiInfo.Text = "$location`n$hint"
}
$uiTarget.Add_SelectionChanged({Update-LexInfo})
$uiMode.Add_SelectionChanged({Update-LexInfo})
Update-LexInfo
if ($SelfTest) { $uiMode.SelectedIndex=2; $uiTarget.SelectedIndex=1; if (!$uiInfo.Text.Contains('.gemini')) {throw 'Target'}; $window.Close(); return }
$timer = [Windows.Threading.DispatcherTimer]::new()
$timer.Interval = [TimeSpan]::FromMilliseconds(350)
$window.Add_Closing({param($sender,$eventArgs) if ($timer.IsEnabled) {$eventArgs.Cancel=$true}})
$timer.Add_Tick({
    if ($script:task.State -in 'Running','NotStarted') {return}
    $timer.Stop()
    $uiLog.Text = (Receive-Job $script:task -ErrorAction SilentlyContinue | Out-String)
    if ($script:task.State -ne 'Completed') {$uiLog.AppendText("操作失败。请检查依赖、目录权限和备份。")}
    Remove-Job $script:task
    $uiRun.IsEnabled=$uiMode.IsEnabled=$uiTarget.IsEnabled=$true
})
$uiRun.Add_Click({
    $action = @('-Check','','-Upgrade','-Remove')[$uiMode.SelectedIndex]
    $platform = $uiTarget.SelectedItem.Content
    if ($uiMode.SelectedIndex -gt 0 -and [Windows.MessageBox]::Show($window,$uiInfo.Text,"$platform · $($uiMode.SelectedItem.Content)",'OKCancel') -ne 'OK') {return}
    $script:task = Start-Job -ArgumentList "$PSScriptRoot/install.ps1",$platform,$action -ScriptBlock {
        param($file,$platform,$action)
        $params = @('-NoProfile','-File',$file,$platform)
        if ($action) {$params += $action}
        & pwsh @params 2>&1
        if ($LASTEXITCODE) {throw 'Failed'}
    }
    $uiRun.IsEnabled=$uiMode.IsEnabled=$uiTarget.IsEnabled=$false
    $uiLog.Text='正在执行，请勿关闭。输出仅在本机显示，可能包含个人路径，请勿分享。'
    $timer.Start()
})
[void]$window.ShowDialog()
