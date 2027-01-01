using BepInEx.Logging;
using GoLani.TextureCore;
using UnityEngine;
using Object = UnityEngine.Object;

namespace GoLani.ItemTextureKoreanChange.Textures;

internal sealed class TextureRegistry(string folder, long budget, ManualLogSource log)
{
    private sealed class Cached(Texture2D texture, int size)
    {
        public readonly Texture2D Texture = texture;
        public readonly int Bytes = size;
        public int References;
    }

    private readonly Dictionary<string, Cached> cache = new();
    private long used;

    private DdsImage Read(TextureEntry entry)
    {
        int size = DdsReader.PayloadSize(entry.Width, entry.Height, entry.MipCount, entry.Format);
        if (size > budget) throw new InvalidDataException($"{entry.Name} exceeds the GPU budget");
        string file = Path.Combine(folder, entry.File);
        long length = new FileInfo(file).Length;
        if (length - size is not (128 or 148))
            throw new InvalidDataException($"{file}: unexpected DDS file length {length}");
        var image = DdsReader.Read(file);
        image.Validate(entry);
        return image;
    }

    // Catch corrupt packages before installing any hooks or invalidating cached icons.
    public void ValidateFiles(RuntimeManifest manifest)
    {
        foreach (var entry in manifest.Textures) Read(entry);
    }

    private static void CheckMetadata(Texture2D texture, TextureEntry entry, TextureFormat format)
    {
        if (texture.width != entry.Width || texture.height != entry.Height || texture.format != format ||
            texture.mipmapCount != entry.MipCount || texture.isDataSRGB != entry.SRgb)
            throw new InvalidDataException($"{entry.Name}: live texture mismatch " +
                $"{texture.width}x{texture.height} {texture.format} mips={texture.mipmapCount} sRGB={texture.isDataSRGB}");
    }

    public Texture2D Acquire(TextureEntry entry, Texture2D original)
    {
        var format = Enum.Parse<TextureFormat>(entry.Format);
        CheckMetadata(original, entry, format);
        if (cache.TryGetValue(entry.Key, out var hit))
        {
            if (!hit.Texture) throw new InvalidOperationException("Cached texture no longer exists");
            hit.References++;
            return hit.Texture;
        }
        if (!SystemInfo.SupportsTextureFormat(format))
            throw new NotSupportedException($"GPU does not support {format}");

        var data = Read(entry);
        int size = data.Payload.Length;
        foreach (var idle in cache.Where(pair => pair.Value.References == 0).ToArray())
        {
            if (used + size <= budget) break;
            Evict(idle.Key, idle.Value);
        }
        if (used + size > budget) throw new InvalidOperationException($"GPU budget full for {entry.Name}");

        var texture = new Texture2D(data.Width, data.Height, format, data.MipCount, linear: !entry.SRgb);
        try
        {
            CheckMetadata(texture, entry, format);
            texture.name = $"GoLani/{entry.Name}";
            texture.filterMode = original.filterMode;
            texture.wrapMode = original.wrapMode;
            texture.anisoLevel = original.anisoLevel;
            texture.mipMapBias = original.mipMapBias;
            Upload(texture, data.Payload);
            texture.Apply(updateMipmaps: false, makeNoLongerReadable: true);
            CheckMetadata(texture, entry, format);
            if (texture.isReadable) throw new InvalidOperationException("Texture upload was not finalized");
            cache.Add(entry.Key, new Cached(texture, size) { References = 1 });
            used += size;
            log.LogInfo($"Uploaded {entry.Name} bytes={size} GPU={used}/{budget}");
            return texture;
        }
        catch
        {
            Object.Destroy(texture);
            throw;
        }
    }

    private static void Upload(Texture2D texture, ReadOnlySpan<byte> payload)
    {
        var bytes = payload.ToArray();
        var handle = System.Runtime.InteropServices.GCHandle.Alloc(bytes, System.Runtime.InteropServices.GCHandleType.Pinned);
        try { texture.LoadRawTextureData(handle.AddrOfPinnedObject(), bytes.Length); }
        finally { handle.Free(); }
    }

    public void Release(string key)
    {
        if (!cache.TryGetValue(key, out var cached) || cached.References <= 0)
            throw new InvalidOperationException($"Unbalanced texture release for {key}");
        cached.References--;
    }

    private void Evict(string key, Cached cached)
    {
        if (cached.Texture) Object.Destroy(cached.Texture);
        used -= cached.Bytes;
        cache.Remove(key);
    }

    public void Unload()
    {
        foreach (var (key, cached) in cache.ToArray())
        {
            if (cached.References == 0) Evict(key, cached);
            else log.LogWarning($"Keeping {key}: {cached.References} property binding(s) still reference it");
        }
    }
}
