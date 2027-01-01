namespace GoLani.TextureCore;

public readonly record struct TextureContext(Binding Binding, string OriginalTextureName, int Width, int Height);

public sealed class BindingMatcher
{
    private readonly Dictionary<TextureContext, TextureEntry> entries = new();
    private readonly HashSet<string> targets = new(StringComparer.Ordinal);

    public BindingMatcher(RuntimeManifest manifest)
    {
        foreach (var entry in manifest.Textures)
        foreach (var binding in entry.Bindings)
        {
            targets.Add(binding.TemplateId);
            var key = new TextureContext(Normalize(binding), entry.Name, entry.Width, entry.Height);
            if (!entries.TryAdd(key, entry))
                throw new InvalidDataException($"Ambiguous binding for {binding.TemplateId} {binding.RendererPath}");
        }
    }

    public bool Targets(string templateId) => targets.Contains(templateId);

    public TextureEntry? Match(TextureContext context)
    {
        if (!RuntimeManifest.Properties.Contains(context.Binding.Property)) return null;
        return entries.GetValueOrDefault(context with { Binding = Normalize(context.Binding) });
    }

    private static Binding Normalize(Binding binding)
    {
        var parts = binding.RendererPath.Split('/');
        for (int i = 0; i < parts.Length; i++)
            parts[i] = Strip(parts[i], "(Clone)");
        // Only the model root is generated. Keep _simple and the entire child path.
        parts[0] = Strip(parts[0], ".generated");
        return binding with
        {
            RendererPath = string.Join('/', parts),
            MaterialName = Strip(Strip(binding.MaterialName, " (Instance)"), "(Clone)")
        };
    }

    private static string Strip(string name, string suffix) =>
        name.EndsWith(suffix, StringComparison.Ordinal) ? name[..^suffix.Length].TrimEnd() : name;
}
