#!/usr/bin/env python3
"""Publish tested Scala adaptations of PiFlow's Spark ML components."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from zipfile import ZipFile

import pyarrow as pa
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from repository_publish import Repository, archive, authenticated, parse_frames, save_json, sha256, submit_candidate, write_input

REVISION = "777361c4e72b2c5457479683916b7c8e635289ff"
ORIGIN = "https://github.com/cas-bigdatalab/piflow"
SOURCE_ROOT = "piflow-bundle/src/main/scala/cn/piflow/bundle/"
PACKAGE = "org.apache.spark.sql.piflow"
VERSION = "1.0"
TRAINING_VERSION = "1.0"
PREDICTION_VERSION = "1.1"
ALGORITHMS = {
    "decision_tree": ("ml_classification", "DecisionTree", "decision tree", ("maxDepth",)),
    "gbt": ("ml_classification", "GBT", "gradient-boosted trees", ("maxDepth", "maxIter")),
    "logistic_regression": ("ml_classification", "LogisticRegression", "logistic regression", ("maxIter",)),
    "multilayer_perceptron": ("ml_classification", "MultilayerPerceptron", "binary multilayer perceptron", ("hiddenLayerSize", "maxIter")),
    "naive_bayes": ("ml_classification", "NaiveBayes", "multinomial naive Bayes", ("smoothing",)),
    "random_forest": ("ml_classification", "RandomForest", "random forest", ("numTrees", "maxDepth")),
    "bisecting_kmeans": ("ml_clustering", "BisectingKMeans", "bisecting k-means", ("k", "maxIter")),
    "gaussian_mixture": ("ml_clustering", "GaussianMixture", "Gaussian mixture", ("k", "maxIter")),
    "kmeans": ("ml_clustering", "Kmeans", "k-means", ("k", "maxIter")),
    "lda": ("ml_clustering", "LDA", "online latent Dirichlet allocation", ("k", "maxIter")),
    "word_to_vec": ("ml_feature", "WordToVec", "Word2Vec", ("column", "vectorSize")),
}
PARAMETERS = {
    "maxDepth": ("integer", 3, "Maximum tree depth from 1 to 15.", dict(minimum=1, maximum=15)),
    "maxIter": ("integer", 8, "Maximum optimizer iterations from 1 to 100.", dict(minimum=1, maximum=100)),
    "numTrees": ("integer", 8, "Number of decision trees from 1 to 100.", dict(minimum=1, maximum=100)),
    "k": ("integer", 2, "Number of clusters or topics from 2 to 32.", dict(minimum=2, maximum=32)),
    "hiddenLayerSize": ("integer", 4, "Width of the single hidden layer from 1 to 256.", dict(minimum=1, maximum=256)),
    "smoothing": ("number", 1.0, "Nonnegative additive smoothing for feature counts.", dict(minimum=0)),
    "column": ("string", "text", "Name of the whitespace-tokenized text column.", dict(minLength=1)),
    "vectorSize": ("integer", 4, "Number of embedding coordinates from 1 to 256.", dict(minimum=1, maximum=256)),
}


def source(checkout, filename):
    return subprocess.check_output(["git", "-C", str(checkout), "show", REVISION + ":" + filename])


def fixture(algorithm):
    if algorithm == "word_to_vec":
        return [{"id": 0, "text": "mountain river river"}, {"id": 1, "text": "river valley mountain"},
                {"id": 2, "text": "mountain plateau valley"}]
    return [{"id": index, "features": [float(1 + index % 3 + 15 * (index // 12)),
                                      float(2 + (index * 13) % 7 + 10 * (1 - index // 12))],
             "label": float(index // 12)} for index in range(24)]


def parameters(names):
    schema, params, documentation = {}, {}, {}
    for name in names:
        kind, value, explanation, limits = PARAMETERS[name]
        schema[name] = dict(type=kind, description=explanation, **limits)
        params[name] = value
        documentation[name] = dict(description=explanation, help=explanation, example=value)
    return schema, params, documentation


def prepare(algorithm, phase, runtime, checkout):
    group, prefix, title, names = ALGORITHMS[algorithm]
    cls = prefix + phase.capitalize() if phase else prefix
    upstream = f"{SOURCE_ROOT}{group}/{cls}.scala"
    raw = source(checkout, upstream)
    license_text = source(checkout, "LICENSE")
    suffix = "_" + phase if phase else ""
    public_name = "piflow_" + algorithm + suffix
    entrypoint = PACKAGE + "." + cls
    training = phase == "training"
    prediction = phase == "prediction"
    version = PREDICTION_VERSION if prediction else TRAINING_VERSION if training else VERSION
    view = "bytes" if training else "records"
    result = "topicDistribution" if algorithm == "lda" else "prediction"
    if algorithm == "word_to_vec":
        input_note = "Arrow records with a string text column."
        output_note = "Input records and an embedding array for each document."
        description = "Train Spark Word2Vec on the input corpus and append the mean token embedding for each document."
    else:
        input_note = "Arrow records with equally sized numeric lists in features."
        if training and group == "ml_classification":
            input_note += " Training also requires numeric class labels in label."
        if training:
            description = f"Train a Spark {title} model on Arrow records and emit the trained model as a ZIP byte stream."
            output_note = "Native Spark ML model packaged as ZIP bytes. Connect to the matching prediction operator."
        else:
            description = f"Apply a trained Spark {title} model to Arrow records and append {result}."
            output_note = f"Input records plus {result}. Predictions are numeric; topic distributions are arrays."
    schema, params, doc_params = parameters(() if prediction else names)
    steps = [dict(id="read", operator="item_source@1.0", inputs={},
                  params={"uri": "context:/piflow/example.jsonl", "view": "records"})]
    bindings = {"source": "read"}
    if prediction:
        steps.insert(0, dict(id="read_train", operator="item_source@1.0", inputs={},
                            params={"uri": "context:/piflow/training.jsonl", "view": "records"}))
        steps.append(dict(id="train", operator=f"piflow_{algorithm}_training@{TRAINING_VERSION}", inputs={"source": "read_train"},
                          params=parameters(names)[1]))
        bindings["model"] = "train"
    steps += [dict(id="process", operator=f"{public_name}@{version}", inputs=bindings, params=params),
              dict(id="receive", operator="client_sink@1.0", inputs={"result": "process"})]
    job = yaml.safe_dump(dict(name=f"PiFlow {title} {phase}".strip(), steps=steps), sort_keys=False)
    evidence = dict(repository=ORIGIN, commit=REVISION, operator=public_name, sources={upstream: sha256(raw)})
    rows = fixture(algorithm)
    files = {"LICENSE": license_text, "upstream/" + upstream: raw, "job.yaml": job.encode(),
             "source-manifest.json": (json.dumps(evidence, indent=2) + "\n").encode(),
             "fixtures/example.jsonl": "".join(json.dumps(row) + "\n" for row in rows).encode(),
             "src/SparkML.scala": (HERE / "SparkML.scala").read_bytes(),
             "src/" + cls + ".scala": (f"package {PACKAGE}\n"
                                        f'object {cls} extends SparkML("{algorithm}", "{phase}")\n').encode()}
    inputs = {"source": input_note}
    if prediction:
        inputs["model"] = f"ZIP byte stream from piflow_{algorithm}_training@{TRAINING_VERSION}."
    if prediction:
        files["fixtures/training.jsonl"] = files["fixtures/example.jsonl"]
    manifest = dict(api_version=2, name=public_name, version=version, role="transform", type="sdk",
                    description=description, icon={"path": "M3 18h18M5 15l5-6 4 3 5-7"},
                    inputs={port: {"representations": ["bytes" if port == "model" else "records"], "formats": []}
                            for port in inputs},
                    outputs={"result": {"view": view}},
                    parameters={"type": "object", "properties": schema, "required": list(schema), "additionalProperties": False},
                    documentation=dict(inputs=inputs, outputs={"result": output_note}, parameters=doc_params, example_job=job),
                    runtime={key: runtime[key] for key in ("image", "archive")},
                    execution={"executor": "jvm", "entrypoint": entrypoint, "config": {}}, build={"language": "scala"},
                    source_public=True, provenance=dict(license="Apache-2.0", source_repository=ORIGIN,
                        source_revision=REVISION, build_instructions=f"Compile src/ using {runtime['name']}@{runtime['version']}. "
                        "See job.yaml for a workflow and fixtures/example.jsonl for example records."))
    return manifest, archive(files), license_text, evidence, params, rows, view


def execute(artifact, manifest, docker, values, params, view):
    with tempfile.TemporaryDirectory(prefix="piflow-ml-verify-") as temporary:
        directory = Path(temporary)
        directory.chmod(0o755)
        (directory / "operator.jar").write_bytes(artifact)
        write_input(directory, values, params)
        inputs = {}
        for name, value in values.items():
            is_bytes = isinstance(value, bytes)
            descriptor = dict(representations=["bytes" if is_bytes else "records"],
                              formats=["binary" if is_bytes else "arrow"], certainty="known")
            if not is_bytes:
                descriptor["schema"] = base64.b64encode(value.schema.serialize().to_pybytes()).decode()
            inputs[name] = descriptor
        save_json(directory / "infer.json", dict(inputs=inputs, params=params))
        name = "piflow-ml-verify-" + directory.name.rsplit("-", 1)[1]
        command = docker + [
            "run", "--name", name, "--rm", "--hostname", "localhost", "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "1400m", "--pids-limit", "256",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=320m", "-v", f"{temporary}:/input:ro",
            "--entrypoint", "/opt/java/bin/java", manifest["runtime"]["image"],
            "--add-opens=java.base/java.nio=ALL-UNNAMED", "-Dio.netty.tryReflectionSetAccessible=true",
            "-cp", "/input/operator.jar:/opt/lib/*", manifest["execution"]["entrypoint"]]
        try:
            inference = subprocess.run(command + ["infer", "/input/infer.json"], capture_output=True, timeout=45)
            if inference.returncode:
                raise RuntimeError(inference.stderr.decode(errors="replace")[-4500:])
            inferred = json.loads(inference.stdout)["outputs"]["result"]
            assert inferred["representations"] == [view]
            result = subprocess.run(command + ["operator", "/input", "/input/params.json"],
                                    capture_output=True, timeout=180)
            if result.returncode:
                raise RuntimeError(result.stderr.decode(errors="replace")[-4500:])
            return parse_frames(result.stdout, {"result": view})["result"]
        except subprocess.TimeoutExpired:
            subprocess.run(docker + ["rm", "-f", name], capture_output=True, timeout=15)
            raise


def assert_result(algorithm, phase, rows, result):
    if phase == "training":
        with ZipFile(io.BytesIO(result)) as model:
            assert any(name.startswith("metadata/part-") for name in model.namelist())
            assert any(not name.startswith("metadata/") for name in model.namelist()), model.namelist()
        return
    assert [row["id"] for row in result] == [row["id"] for row in rows], result
    if algorithm == "word_to_vec":
        assert all(len(row["embedding"]) == 4 and any(row["embedding"]) for row in result)
    elif algorithm == "lda":
        assert all(len(row["topicDistribution"]) == 2 and abs(sum(row["topicDistribution"]) - 1) < 1e-7 for row in result)
    else:
        values = [row["prediction"] for row in result]
        assert set(values) <= {0.0, 1.0}
        if ALGORITHMS[algorithm][0] == "ml_classification":
            assert sum(row["label"] == value for row, value in zip(rows, values)) >= len(rows) * 0.8
        else:
            assert set(values) == {0.0, 1.0}, values


def publish_pair(repo, algorithm, runtime, args, pending, versions):
    phases = ("",) if algorithm == "word_to_vec" else ("training", "prediction")
    model = None
    for phase in phases:
        manifest, payload, license_text, info, params, rows, view = prepare(algorithm, phase, runtime, args.checkout)
        public_name = manifest["name"]
        model_file = args.output / ("model-" + algorithm + ".zip")
        version = manifest["version"]
        if (public_name, version) in versions:
            if phase == "training" and (f"piflow_{algorithm}_prediction", PREDICTION_VERSION) not in versions:
                if not model_file.exists():
                    published = repo.call(f"/v1/operators/{public_name}/{version}")
                    artifact = repo.blob(published["artifact"])
                    values = {"source": pa.Table.from_pylist(rows)}
                    saved = execute(artifact, published, shlex.split(args.docker), values, params, view)
                    assert_result(algorithm, phase, rows, saved)
                    model_file.write_bytes(saved)
                model = model_file.read_bytes()
            print("EXISTS", public_name, flush=True)
            continue

        def verify(artifact, candidate, submission):
            nonlocal model
            values = {"source": pa.Table.from_pylist(rows)}
            if phase == "prediction":
                values["model"] = model
            result = execute(artifact, manifest, shlex.split(args.docker), values, params, view)
            assert_result(algorithm, phase, rows, result)
            if phase == "training":
                model = result
                model_file.write_bytes(result)

        artifact_digest, source_digest = submit_candidate(repo, manifest, payload, license_text, pending,
                                                           verify, ["PiFlow", "Machine learning"])
        save_json(args.output / (public_name + ".json"), dict(info, version=version, artifact_sha256=artifact_digest,
                                                               archive_sha256=source_digest, status="passed"))
        print("PUBLISHED", public_name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    authenticated(parser)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--docker", default="docker")
    parser.add_argument("--workers", type=int, default=3, choices=range(1, 7))
    parser.add_argument("algorithms", nargs="*")
    args = parser.parse_args()
    if set(args.algorithms) - ALGORITHMS.keys():
        parser.error("unknown Spark ML algorithm")
    origin = urlsplit(args.url)
    if origin.scheme != "https" and not (origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1", "::1"}):
        parser.error("remote publication requires HTTPS")
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    repo = Repository(args.url)
    versions = {(entry["name"], entry["version"]) for entry in repo.call("/v1/operators")}
    runtime = next(entry for entry in repo.call("/v1/runtimes")
                   if (entry["name"], entry["version"]) == ("piflow-spark-ml", "1.0"))
    repo.login(args)
    token_id = None
    errors = []
    try:
        pending = {(entry["manifest"]["name"], entry["manifest"]["version"]): entry
                   for entry in repo.call("/api/admin/submissions", admin=True)
                   if entry["status"] == "pending" and entry["submitter"] == "dacp-examples"}
        token = repo.call("/api/admin/tokens", "POST", {"submitter": "dacp-examples"}, admin=True)
        token_id, repo.token = token["id"], token["token"]
        with ThreadPoolExecutor(max_workers=args.workers) as workers:
            futures = {name: workers.submit(publish_pair, repo, name, runtime, args, pending, versions)
                       for name in dict.fromkeys(args.algorithms or ALGORITHMS)}
            for name, future in futures.items():
                try:
                    future.result()
                except Exception as error:
                    errors.append(name)
                    print("FAILED", name, str(error), flush=True)
    finally:
        try:
            if token_id:
                repo.call("/api/admin/tokens/" + token_id, "DELETE", admin=True)
        finally:
            repo.call("/api/admin/logout", "POST", {}, admin=True)
    if errors:
        raise SystemExit("Unpublished: " + ", ".join(errors))


if __name__ == "__main__":
    main()
