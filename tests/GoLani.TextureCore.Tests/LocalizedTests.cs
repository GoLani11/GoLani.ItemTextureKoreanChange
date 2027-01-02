using System.Text.Json.Nodes;
using Xunit;

namespace GoLani.TextureCore.Tests;

public class LocalizedTests
{
    private static readonly string Root = Path.GetFullPath("../../../../../workspace/phase1", AppContext.BaseDirectory);
    private static readonly string Manifest = Path.Combine(Root, "manifest.localized.json");

    [Fact]
    public void Phase2MergedPackageResolvesEveryBindingWhenPresent()
    {
        var folder = Path.GetFullPath("../phase2", Root);
        var path = Path.Combine(folder, "manifest.localized.json");
        if (!File.Exists(path)) return;
        var manifest = ManifestLoader.Load(path);
        Assert.Equal(RuntimeManifest.Localized, manifest.Mode);
        Assert.Equal(140, manifest.Textures.Length);
        Assert.Equal(661, manifest.Textures.Sum(t => t.Bindings.Length));
        Assert.Equal(85, manifest.Textures.SelectMany(t => t.Bindings).Select(b => b.TemplateId).Distinct().Count());
        Assert.Equal(91, manifest.Textures.Count(t => t.Bindings[0].Property == "_MainTex"));
        Assert.Equal(36, manifest.Textures.Count(t => t.Bindings[0].Property == "_SpecMap"));
        Assert.Equal(13, manifest.Textures.Count(t => t.Bindings[0].Property == "_BumpMap"));
        var meds = manifest.Textures.Skip(36).Take(31).ToArray();
        Assert.Equal(18, meds.Count(t => t.Bindings[0].Property == "_MainTex"));
        Assert.Equal(8, meds.Count(t => t.Bindings[0].Property == "_SpecMap"));
        Assert.Equal(5, meds.Count(t => t.Bindings[0].Property == "_BumpMap"));
        var tablets = meds.Where(t => t.Name is "item_ibuprofen_LOD0_nrm" or "item_augmentin_LOD0_nrm").ToArray();
        Assert.Equal(2, tablets.Length);
        Assert.Equal(tablets[0].OriginalSha256, tablets[1].OriginalSha256);
        Assert.NotEqual(tablets[0].PayloadSha256, tablets[1].PayloadSha256);
        Assert.All(manifest.Textures.Where(t => t.Bindings[0].Property == "_BumpMap"), t => Assert.False(t.SRgb));
        Assert.Equal(2, meds.Count(t => t.Name.Contains("tigzresq") && t.Format == "DXT1"));
        var matcher = new BindingMatcher(manifest);
        foreach (var entry in manifest.Textures)
        {
            DdsReader.Read(Path.Combine(folder, entry.File)).Validate(entry);
            foreach (var binding in entry.Bindings)
                Assert.Same(entry, matcher.Match(new(binding, entry.Name, entry.Width, entry.Height)));
        }
    }

    [Fact]
    public void Tier2ResolvesAllBindingsIncludingInfoMoney()
    {
        var folder = Path.GetFullPath("../tier2", Root);
        var manifest = ManifestLoader.Load(Path.Combine(folder, "manifest.localized.json"));
        Assert.Equal(RuntimeManifest.Localized, manifest.Mode);
        Assert.Equal(808, manifest.Textures.Length);
        Assert.Equal(2623, manifest.Textures.Sum(t => t.Bindings.Length));
        var first = ManifestLoader.Load(Path.GetFullPath("../phase2/manifest.localized.json", Root));
        Assert.Equal(first.Textures.Select(t => t.PayloadSha256),
            manifest.Textures.Take(140).Select(t => t.PayloadSha256));
        var ammo = manifest.Textures.Skip(140).Take(68).ToArray();
        Assert.Equal(ManifestLoader.Load(Path.Combine(folder, "manifest.ammo.json"))
            .Textures.Select(t => t.PayloadSha256), ammo.Select(t => t.PayloadSha256));
        Assert.Equal(39, ammo.Count(t => t.Bindings[0].Property == "_MainTex"));
        Assert.Equal(26, ammo.Count(t => t.Bindings[0].Property == "_SpecMap"));
        Assert.Equal(3, ammo.Count(t => t.Bindings[0].Property == "_BumpMap"));
        Assert.Equal(213, ammo.SelectMany(t => t.Bindings).Select(b => b.TemplateId).Distinct().Count());
        var barter = manifest.Textures.Skip(208).Take(90).ToArray();
        Assert.Equal(59, barter.Count(t => t.Bindings[0].Property == "_MainTex"));
        Assert.Equal(23, barter.Count(t => t.Bindings[0].Property == "_SpecMap"));
        Assert.Equal(8, barter.Count(t => t.Bindings[0].Property == "_BumpMap"));
        Assert.Equal(64, barter.SelectMany(t => t.Bindings).Select(b => b.TemplateId).Distinct().Count());
        Assert.Equal(4, barter.Single(t => t.Name == "scrap_d").Bindings.Select(b => b.TemplateId).Distinct().Count());
        Assert.Equal(2, barter.Single(t => t.Name == "wd40_DIF").Bindings.Select(b => b.TemplateId).Distinct().Count());
        var remaining = manifest.Textures.Skip(298).Take(274).ToArray();
        Assert.Equal(ManifestLoader.Load(Path.Combine(folder, "manifest.barter_b.json"))
            .Textures.Select(t => t.PayloadSha256), remaining.Select(t => t.PayloadSha256));
        Assert.Equal(124, remaining.Count(t => t.Bindings[0].Property == "_MainTex"));
        Assert.Equal(86, remaining.Count(t => t.Bindings[0].Property == "_SpecMap"));
        Assert.Equal(64, remaining.Count(t => t.Bindings[0].Property == "_BumpMap"));
        Assert.Equal(200, remaining.SelectMany(t => t.Bindings).Select(b => b.TemplateId).Distinct().Count());
        var info = manifest.Textures.Skip(572).ToArray();
        Assert.Equal(ManifestLoader.Load(Path.Combine(folder, "manifest.info_money.json"))
            .Textures.Select(t => t.PayloadSha256), info.Select(t => t.PayloadSha256));
        Assert.Equal(205, info.Count(t => t.Bindings[0].Property == "_MainTex"));
        Assert.Equal(28, info.Count(t => t.Bindings[0].Property == "_SpecMap"));
        Assert.Equal(3, info.Count(t => t.Bindings[0].Property == "_BumpMap"));
        Assert.Equal(230, info.SelectMany(t => t.Bindings).Select(b => b.TemplateId).Distinct().Count());
        var matcher = new BindingMatcher(manifest);
        foreach (var entry in manifest.Textures)
        {
            DdsReader.Read(Path.Combine(folder, entry.File)).Validate(entry);
            foreach (var binding in entry.Bindings)
                Assert.Same(entry, matcher.Match(new(binding, entry.Name, entry.Width, entry.Height)));
        }
    }

    [Fact]
    public void LiveCorrectionsResolveOnTheOriginalRendererSlots()
    {
        var folder = Path.GetFullPath("../phase2", Root);
        var manifest = ManifestLoader.Load(Path.Combine(folder, "manifest.localized.json"));
        Assert.Equal(140, manifest.Textures.Length);
        Assert.Equal(661, manifest.Textures.Sum(t => t.Bindings.Length));
        var matcher = new BindingMatcher(manifest);
        string[] names = [
            "item_medkit_LOD0_diff", "item_medkit_LOD0_nrm", "item_medkit_LOD0_gloss",
            "item_alcohol_vodka_LOD0_diff", "item_alcohol_vodka_LOD0_nrm", "item_food_vodka_G",
            "item_galette_pack_LOD0_diff", "item_meds_core_medical_surgical_kit_LOD0_diff",
            "item_meds_core_medical_surgical_kit_LOD0_gloss", "item_analgin_LOD0_diff", "item_analgin_LOD0_gloss"
        ];
        foreach (var name in names)
        {
            var entry = manifest.Textures.Single(t => t.Name == name);
            DdsReader.Read(Path.Combine(folder, entry.File)).Validate(entry);
            foreach (var binding in entry.Bindings)
                Assert.Same(entry, matcher.Match(new(binding, name, entry.Width, entry.Height)));
            if (name.StartsWith("item_analgin_"))
                Assert.Equal(2, entry.Bindings.Count(b => b.TemplateId == "590c661e86f7741e566b646a"
                    && b.Role == "UsePrefab"));
        }
    }

    [Fact]
    public void LocalizedChainsMatchTheAuditedBindings()
    {
        var original = ManifestLoader.Load(Path.Combine(Root, "manifest.passthrough.json"));
        var localized = ManifestLoader.Load(Manifest);
        Assert.Equal(RuntimeManifest.Localized, localized.Mode);
        Assert.NotEqual(original.ContentFingerprint, localized.ContentFingerprint);
        Assert.Equal(17, localized.Textures.Length);
        var matcher = new BindingMatcher(localized);
        foreach (var before in original.Textures)
        {
            var entry = localized.Textures.Single(t => t.Key == before.Key);
            Assert.Equal($"localized/{before.Name}.dds", entry.File);
            Assert.Equal(before.OriginalSha256, entry.OriginalSha256);
            DdsReader.Read(Path.Combine(Root, entry.File)).Validate(entry);
            foreach (var binding in before.Bindings)
                Assert.Same(entry, matcher.Match(new(binding, before.Name, before.Width, before.Height)));
        }
    }

    [Fact]
    public void AlyonkaResolvesAllThreePropertiesOnEverySlot()
    {
        var manifest = ManifestLoader.Load(Manifest);
        var matcher = new BindingMatcher(manifest);
        var maps = manifest.Textures.Where(t => t.Name.StartsWith("item_alyonka_"))
            .ToDictionary(t => t.Bindings[0].Property);
        Assert.Equal(3, maps.Count);
        Assert.False(maps["_BumpMap"].SRgb);
        Assert.Equal("DXT5", maps["_BumpMap"].Format);
        Assert.Equal(6, manifest.Textures.Count(t => t.Bindings[0].Property == "_SpecMap"));
        foreach (var t in manifest.Textures)
            DdsReader.Read(Path.Combine(Root, t.File)).Validate(t);
        foreach (var binding in maps["_MainTex"].Bindings)
        foreach (string property in RuntimeManifest.Properties)
        {
            var map = maps[property];
            Assert.Same(map, matcher.Match(new(binding with { Property = property }, map.Name, 1024, 1024)));
        }
    }

    [Fact]
    public void RejectsSrgbNormalMap()
    {
        var json = JsonNode.Parse(File.ReadAllText(Manifest))!;
        var normal = json["textures"]!.AsArray().Single(t => t!["name"]!.GetValue<string>() == "item_alyonka_LOD0_nrm");
        normal!["sRGB"] = true;
        Assert.Throws<InvalidDataException>(() => ManifestLoader.Parse(json.ToJsonString()));
    }

    [Fact]
    public void ColaSharedSecondaryMapsStayExcluded()
    {
        var manifest = ManifestLoader.Load(Manifest);
        var matcher = new BindingMatcher(manifest);
        var cola = manifest.Textures.Where(t => t.Name.Contains("cola")).ToArray();
        Assert.Equal(2, cola.Length);
        foreach (var binding in cola.SelectMany(t => t.Bindings))
        {
            Assert.Equal("_MainTex", binding.Property);
            Assert.Null(matcher.Match(new(binding with { Property = "_BumpMap" }, "item_tarcola_LOD0_nrm", 512, 512)));
            Assert.Null(matcher.Match(new(binding with { Property = "_SpecMap" }, "item_tarcola_LOD0_gloss", 512, 512)));
        }
    }

    [Theory]
    [InlineData("_Cube")]
    [InlineData("_DetailAlbedoMap")]
    public void UnknownPropertiesFailClosed(string property)
    {
        var json = JsonNode.Parse(File.ReadAllText(Manifest))!;
        json["textures"]![0]!["bindings"]![0]!["property"] = property;
        Assert.Throws<InvalidDataException>(() => ManifestLoader.Parse(json.ToJsonString()));
    }

    [Theory]
    [InlineData("passthrough/a.dds")]
    [InlineData("testpattern/a.dds")]
    [InlineData("localized/../a.dds")]
    [InlineData("localized/a.dds\n")]
    public void RejectsInvalidLocalizedPath(string file)
    {
        var json = JsonNode.Parse(File.ReadAllText(Manifest))!;
        json["textures"]![0]!["file"] = file;
        Assert.Throws<InvalidDataException>(() => ManifestLoader.Parse(json.ToJsonString()));
    }
}
