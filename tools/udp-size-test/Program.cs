using UniversalDreamcastPatcher.Core.Patching;

// Headless CLI harness around UDP's Core library.
// Usage: harness <source.cue|gdi|chd> <patch.dcp> <outputDir> [format=Gdi|CueBin]
// Prints machine-readable result lines on stdout so experiments can be diffed.

if (args.Length < 3)
{
    Console.Error.WriteLine("Usage: harness <source.cue|gdi|chd> <patch.dcp> <outputDir> [format=Gdi|CueBin]");
    return 2;
}

var format = args.Length >= 4 && string.Equals(args[3], "CueBin", StringComparison.OrdinalIgnoreCase)
    ? OutputDiscImageFormat.CueBin
    : OutputDiscImageFormat.Gdi;

var options = new PatchApplyOptions
{
    SourceDiscImagePath = Path.GetFullPath(args[0]),
    DcpPatchPath = Path.GetFullPath(args[1]),
    OutputFolder = Path.GetFullPath(args[2]),
    OutputFormat = format,
    PreserveCustomIpBinAsync = () => Task.FromResult(false),
};

var progress = new Progress<string>(s => Console.WriteLine("[udp] " + s));
var result = await PatchApplier.ApplyAsync(options, progress);
Console.WriteLine($"SUCCESS={result.Success}");
Console.WriteLine($"ERROR={result.ErrorMessage}");
Console.WriteLine($"FOLDER={result.ProducedOutputFolder}");
Console.WriteLine($"FILES_PATCHED={result.FilesPatched}");
Console.WriteLine($"FILES_OVERWRITTEN={result.FilesOverwritten}");
Console.WriteLine($"FILES_ADDED={result.FilesAdded}");
return result.Success ? 0 : 1;
