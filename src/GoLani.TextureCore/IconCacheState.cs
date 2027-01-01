using System.Text.Json;

namespace GoLani.TextureCore;

public static class IconCacheState
{
    public static bool ClearIfChanged(string folder, string fingerprint, Action clear)
    {
        string state = Path.Combine(folder, ".state.json");
        if (File.Exists(state))
        {
            try
            {
                using var previous = JsonDocument.Parse(File.ReadAllBytes(state));
                if (previous.RootElement.ValueKind == JsonValueKind.Object &&
                    previous.RootElement.TryGetProperty("contentFingerprint", out var saved) &&
                    saved.ValueKind == JsonValueKind.String && saved.GetString() == fingerprint) return false;
            }
            catch (JsonException) { /* Incomplete state is a cache miss. */ }
        }

        // Verify that state is writable before clearing. Never mark a failed clear as complete.
        string temp = state + ".tmp";
        try
        {
            File.WriteAllText(temp, JsonSerializer.Serialize(new { contentFingerprint = fingerprint }));
            clear();
            File.Move(temp, state, overwrite: true);
            return true;
        }
        finally { File.Delete(temp); }
    }
}
