# Coordinated dependency checks

Daily CI resolves the default branch of each companion SDK at the start of
the run. The resolved commits feed the Humble and Jazzy
jobs, including the native sources used to build Transport. Both ROS distributions
therefore use the same revisions even when a dependency moves during the run.

For a same-repository pull request in the official organization from a
`release/*` branch, CI first looks for the exact same branch in each official
dependency. Missing branches use the default branch. Failed remote lookups
stop the run. Fork pull requests always use the default branches.

For a manual run, set a repository input such as `transport_ref` or
`hand_cpp_ref` to a branch, tag or full commit SHA. These inputs take priority
over the shared `dependency_ref`. Leave both blank to use the repository's
default branch. A shared ref must exist in every selected dependency that
has no override. Use the individual inputs when testing unrelated commits.

The published installation manifest in `requirements/source-versions.txt`
remains pinned independently from these daily CI inputs. Docker builds the
Arm and Transport wheels from the selected sources, then pins the image's
copy of the ROS package and constraints to those wheel versions. Tests check
both installed versions and the required native features. Normal installations
and the default environment check retain the published version pair.
