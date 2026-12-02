# Synthesises test clips (16 kHz mono PCM16) with Windows' built-in TTS. Output: scripts/wavs/*.wav (git-ignored)
Add-Type -AssemblyName System.Speech
$out = Join-Path $PSScriptRoot "wavs"
New-Item -ItemType Directory -Force $out | Out-Null
$clips = [ordered]@{
  "a_plain"      = "I am running late, so please start the meeting without me."
  "b_punct"      = "Hi Rahul comma new line I will see you tomorrow full stop"
  "c_pause"      = "We should meet on Saturday. ... ... ... no wait, Sunday works better."
  "d_command"    = "delete last word"
  "f_newline"    = "new line"
  "g_newpara"    = "new paragraph"
  "h_inline"     = "first item comma new paragraph second item"
  "i_literal"    = "my notice period ends on Friday and colon cancer screening is next week"
  "e_filler"     = "Um, so uh I think we should, uh, meet tomorrow."
}
foreach ($k in $clips.Keys) {
  $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
  $s.SetOutputToWaveFile((Join-Path $out "$k.wav"), $fmt)
  $s.Speak($clips[$k])
  $s.Dispose()
  Write-Host "wrote $k.wav"
}
