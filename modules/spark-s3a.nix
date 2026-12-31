# Hadoop's S3A connector for a Spark package (docs/plans/SPARK.md, 3.2
# and decision 19): hadoop-aws and its analytics accelerator from the
# package's own Hadoop, and the AWS SDK bundle it was built against, which
# the pin's lean Hadoop leaves out. One derivation, so it has one store
# path on every host of a release: a Spark cluster's hosts, a Kubernetes
# driver, and the executor image its k3s cluster builds.
#
#   s3aJars = pkgs.callPackage ./spark-s3a.nix { inherit package; };
#   "spark.executor.extraClassPath" = "${s3aJars}/*";
{ lib, fetchurl, runCommand, package }:

let
  # The bundle is the one hadoop-aws 3.4.2 was built against
  # (hadoop-project's aws-java-sdk-v2.version); another Hadoop needs its own.
  awsSdkBundle = fetchurl {
    url = "https://repo1.maven.org/maven2/software/amazon/awssdk/bundle/2.29.52/bundle-2.29.52.jar";
    hash = "sha256-YmOPMwRWkMa8XklrVLCy6Jqa04y+2s324Bf+pryF9Vw=";
  };
in
assert lib.assertMsg (package.hadoop.version == "3.4.2")
  "spark-s3a.nix: the AWS SDK bundle here is for Hadoop 3.4.2, but this Spark has Hadoop ${package.hadoop.version}";
# Hadoop's two jars are copied, not linked, so an image that carries
# these needn't carry all of Hadoop too.
runCommand "spark-s3a-jars" { } ''
  mkdir $out
  cp ${package.hadoop}/share/hadoop/tools/lib/hadoop-aws-*.jar $out/
  cp ${package.hadoop}/share/hadoop/tools/lib/analyticsaccelerator-s3-*.jar $out/
  ln -s ${awsSdkBundle} $out/aws-sdk-bundle.jar
''
