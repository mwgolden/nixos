# The PySpark Connect client at a Spark cluster's own version
# (docs/plans/SPARK.md, decision 10 and story 2.3): pyspark-client, the
# thin client without Spark's jars, built from PyPI with the template's
# Python and its packages. A Connect client mustn't be newer than its
# server, and the pin's python3Packages.pyspark is newer than its Spark.
#
#   pysparkClient = pkgs.callPackage ./pyspark-client.nix { version = "4.0"; };
#   python = pkgs.python3.withPackages (ps: [ (pysparkClient ps) ]);
#
# version is the cluster's Spark minor version, as settings.version gives
# it; each one has its release and hash here.
{ lib, version }:

let
  releases = {
    "4.0" = { version = "4.0.1"; hash = "sha256-C/ivTsgJkGQ0F1sfJSBNlQe10tNYqCresegSYpKzd1s="; };
  };
  release = releases.${version} or (throw "pyspark-client.nix: no pyspark-client for Spark ${version}");
in
ps:
ps.buildPythonPackage {
  pname = "pyspark-client";
  inherit (release) version;
  pyproject = true;
  src = ps.fetchPypi {
    pname = "pyspark_client";
    inherit (release) version hash;
  };
  build-system = [ ps.setuptools ];
  dependencies = with ps; [ pandas pyarrow grpcio grpcio-status googleapis-common-protos numpy ];
  # Its own tests need a Spark server.
  doCheck = false;
  pythonImportsCheck = [ "pyspark.sql.connect.session" ];
  meta = {
    description = "The Spark Connect client for PySpark, at a cluster's version";
    homepage = "https://spark.apache.org/";
    license = lib.licenses.asl20;
  };
}
