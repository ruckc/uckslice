#include "uck_slicer.h"

#include <cstdio>
#include <cstring>
#include <exception>
#include <fstream>
#include <map>
#include <string>

#include <nlohmann/json.hpp>

#include "libslic3r/Config.hpp"
#include "libslic3r/GCode/GCodeProcessor.hpp"
#include "libslic3r/Model.hpp"
#include "libslic3r/PrintConfig.hpp"
#include "libslic3r/Print.hpp"
#include "libslic3r/TriangleMesh.hpp"
#include "libslic3r/Utils.hpp"

using namespace Slic3r;
using json = nlohmann::json;

namespace {

void put(char* dst, unsigned long len, const std::string& s) {
    if (!dst || !len) return;
    std::snprintf(dst, len, "%s", s.c_str());
}

// Flat {key: string | [strings]} -> config, using the same string syntax as Orca's preset JSON loader.
void apply_overrides(DynamicPrintConfig& cfg, const char* path) {
    std::ifstream f(path);
    json j; f >> j;
    ConfigSubstitutionContext ctx(ForwardCompatibilitySubstitutionRule::Enable);
    for (auto it = j.begin(); it != j.end(); ++it) {
        std::string v;
        if (it.value().is_array()) {
            bool first = true;
            for (auto& e : it.value()) { if (!first) v += ";"; first = false; v += e.is_string() ? e.get<std::string>() : e.dump(); }
        } else {
            v = it.value().is_string() ? it.value().get<std::string>() : it.value().dump();
        }
        cfg.set_deserialize(it.key(), v, ctx);
    }
}

} // namespace

extern "C" const char* uck_version(void) { return "uckslice-shim 0.1"; }

extern "C" int uck_slice(const uck_slice_request* req, char* err, unsigned long err_len, char* stats, unsigned long stats_len) {
    put(err, err_len, ""); put(stats, stats_len, "{}");
    try {
        if (!req || !req->model_path || !req->out_gcode_path) { put(err, err_len, "bad request"); return 2; }

        DynamicPrintConfig config = DynamicPrintConfig::full_print_config();
        for (int i = 0; i < req->n_config_paths; ++i) {
            ConfigSubstitutionContext ctx(ForwardCompatibilitySubstitutionRule::Enable);
            std::map<std::string, std::string> kv; std::string reason;
            int rc = config.load_from_json(req->config_paths[i], ctx, false, kv, reason);
            if (rc != 0) { put(err, err_len, "cannot load config " + std::string(req->config_paths[i]) + ": " + reason); return 3; }
        }
        if (req->overrides_path && *req->overrides_path) apply_overrides(config, req->overrides_path);

        ConfigSubstitutionContext mctx(ForwardCompatibilitySubstitutionRule::Enable);
        Model model = Model::read_from_file(req->model_path, nullptr, &mctx, LoadStrategy::AddDefaultInstances);
        if (model.objects.empty()) { put(err, err_len, "model has no objects"); return 4; }

        if (req->center_on_bed) {
            const auto* area = config.option<ConfigOptionPoints>("printable_area");
            if (area && !area->values.empty()) {
                BoundingBoxf bb(area->values);
                model.center_instances_around_point(bb.center());
            }
        }

        Print print;
        for (ModelObject* mo : model.objects) { mo->ensure_on_bed(); print.auto_assign_extruders(mo); }
        print.apply(model, config);
        StringObjectException v = print.validate();
        if (!v.string.empty()) { put(err, err_len, "validation: " + v.string); return 5; }
        print.set_status_silent();
        print.process();
        GCodeProcessorResult result;
        print.export_gcode(req->out_gcode_path, &result, nullptr);

        const auto& ps = result.print_statistics;
        double t = ps.modes[static_cast<size_t>(PrintEstimatedStatistics::ETimeMode::Normal)].time;
        json s = {{"estimated_seconds", t}, {"layers", print.objects().empty() ? 0 : (int) print.objects().front()->layer_count()}};
        put(stats, stats_len, s.dump());
        return 0;
    } catch (const std::exception& e) {
        put(err, err_len, std::string("exception: ") + e.what());
        return 1;
    } catch (...) {
        put(err, err_len, "unknown exception");
        return 1;
    }
}
