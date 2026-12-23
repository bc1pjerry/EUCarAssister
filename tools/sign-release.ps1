# Maintainer only. The per-user key is generated in Windows CNG and never exported.
using namespace System.Security.Cryptography
param([switch]$Initialize, [string]$MessageFile)
$ErrorActionPreference = 'Stop'
$name = 'EUCarAssister-Releases-v1'
$provider = [CngProvider]::MicrosoftSoftwareKeyStorageProvider
if ([CngKey]::Exists($name, $provider)) {
    $key = [CngKey]::Open($name, $provider)
} elseif ($Initialize) {
    $options = [CngKeyCreationParameters]::new()
    $options.Provider = $provider
    $options.ExportPolicy = [CngExportPolicies]::None
    $options.KeyUsage = [CngKeyUsages]::Signing
    $key = [CngKey]::Create([CngAlgorithm]::ECDsaP256, $name, $options)
} else {
    throw 'Signing key is unavailable. Do not replace the trusted key silently.'
}
try {
    if ($key.ExportPolicy -ne [CngExportPolicies]::None) { throw 'Unexpected key export policy' }
    if ($Initialize) {
        [Convert]::ToBase64String($key.Export([CngKeyBlobFormat]::EccPublicBlob))
    } else {
        $message = [IO.File]::ReadAllBytes($MessageFile)
        $signer = [ECDsaCng]::new($key)
        try {
            $signer.HashAlgorithm = [CngAlgorithm]::Sha256
            [Convert]::ToBase64String($signer.SignData($message))
        } finally { $signer.Dispose() }
    }
} finally { $key.Dispose() }
