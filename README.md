# apigee-gitlab-cicd

This example deploys Apigee Edge resources through a manual GitLab pipeline.

> **Disclaimer**
>
> This project was updated for completeness before archiving to show how to
> use the latest Darumatic CI/CD image at the time of the update
> (`darumatic/apigee-cicd:0.59.0`). It was tested offline only.
> There is no guarantee it will work out of the box.

## Run a pipeline

1. Use a GitLab runner with Docker access to the public image. In **Settings >
   CI/CD > Variables**, set `APIGEE_ORG`, `APIGEE_USERNAME` and `APIGEE_PASSWORD`
   for a non-interactive account. Mask the password and protect credentials.
   For machine-user OAuth, set `APIGEE_IS_TOKEN=true` and supply
   `APIGEE_ZONENAME` if required. Use a trusted, protected ref.
2. Open **Build > Pipelines > New pipeline**. To try the included example,
   select `SYNC_MODE=selected`, `RESOURCES=apis`, `NAMES=helloworld` and
   `ENVIRONMENTS=test`. The sample uses a public mock backend.
3. Review **plan** and its `child.yml` artifact. Stop here for a preview.
   Start **deploy** to run the generated jobs. Check the target organisation
   first. The sample names `helloworld` and `oauth` may already exist.

## Scope

- `changed` (default) compares HEAD to its first parent. The first commit
  includes all tracked resources. Changes under one proxy bundle deploy it
  once per environment. Removing an entire resource never schedules a delete.
- `selected` deploys explicitly named resources regardless of Git changes.
- `full` includes unchanged resources within the selected filters.
  For everything, set `RESOURCES=all` and leave `NAMES` blank.

Use comma-separated types, exact names and environments. Names apply across
selected types. The defaults are `apis` and `test`. To change the default mode,
edit `SYNC_MODE.value` in `.gitlab-ci.yml`. No matches produce a no-op child.

| Type | Tracked input |
| --- | --- |
| `targetservers`, `caches`, `keyvaluemaps` | `environments/<env>/<type>/<name>.json` |
| `sharedflows` | `sharedflows/<name>.zip` containing `sharedflowbundle/` |
| `apis` | `api-proxies/<name>/apiproxy/` |
| `apiproducts` | `apiproducts/<name>.json` (once per organisation) |

The JSON `name` must match the filename. Keep secrets out of Git. **KVM push
can delete remote keys omitted from the local entry list.** Products can affect
production even when only `test` is selected. Deployments can replace revisions.
Proxy linting runs first unless disabled, then configuration, shared flows,
proxies and products. The bundled Postman collection targets Postman Echo,
so it is not a deployment check.

## Test locally

Python 3.10+ and Git are sufficient for the planner tests. The image also
checks the generated arguments against the installed CLI without contacting Edge.

```sh
python3 -m unittest -v
SYNC_MODE=selected NAMES=helloworld python3 pipeline.py
docker run --rm --network none -v "$PWD:/project:ro" -w /project darumatic/apigee-cicd:0.59.0 python -B -m unittest -v
```
