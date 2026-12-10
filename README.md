# Cloud Computing Coursework: Kubernetes Deployment, Monitoring and Load Testing

This repository contains the configuration files and code for my Cloud Computing coursework. The work was done on a MicroK8s cluster in the University Apporto VM. It covers deploying a Java prime-check web application, building a monitoring stack, writing a load generator, and benchmarking the application.

## Overview

| Component | Purpose | Access |
|-----------|---------|--------|
| Java benchmark app (`nclcloudcomputing/javabenchmarkapp`) | Tomcat app exposing `/primecheck` | NodePort `30000` |
| Headlamp | Kubernetes web UI | Port-forward to `localhost:8081` |
| kube-state-metrics | Kubernetes object state metrics | Internal Service, port `8080` |
| Node Exporter | Linux node CPU, memory and filesystem metrics | DaemonSet, port `9100` |
| cAdvisor (built into kubelet) | Container CPU and memory metrics | Scraped from kubelet, port `10250` |
| Prometheus | Metrics collection | Port-forward to `localhost:9090` |
| Grafana | Dashboards | NodePort `30080` |
| Local registry | Stores the load generator image | NodePort `32000` |
| Load generator | Python client that sends requests at a set rate | Kubernetes Deployment |


## Task 1: Java app and Kubernetes UI

- Deployed one replica of `nclcloudcomputing/javabenchmarkapp` with a Deployment.
- Exposed it with a NodePort Service: node port `30000` forwards to container port `8080`.
- Verified the endpoint:

  ```bash
  curl -i --max-time 10 http://localhost:30000/primecheck
  ```

  The response was `HTTP/1.1 200` with a body such as `Time: 239 ms`.
- Deployed **Headlamp** as the Kubernetes UI. The chart was rendered with Helm to `headlamp.yaml` and applied with `kubectl`. The MicroK8s Dashboard add-on was disabled.
- Accessed Headlamp with a port-forward and a ServiceAccount token:

  ```bash
  kubectl -n kube-system port-forward svc/headlamp 8081:80
  ```

## Task 2: Monitoring stack

All monitoring components run in the `monitoring` namespace.

| Source | What it measures |
|--------|------------------|
| kube-state-metrics | Kubernetes object state, such as pod status and Deployment replica counts |
| Node Exporter | Linux host resources: node CPU, memory, filesystems |
| cAdvisor | Container resource usage, including the Java container's CPU and memory |

**Setup summary**

- **kube-state-metrics**: one replica with read access to nodes, pods, Deployments and DaemonSets.
- **Node Exporter**: a DaemonSet using host network and PID namespaces, with the host root filesystem mounted read-only.
- **Prometheus**: ServiceAccount for discovery, ConfigMap for scrape settings, ClusterIP Service on port `9090`. Scrape interval is 15 s with a 10 s timeout. Samples are stored in an `emptyDir`, so history is lost if the pod is replaced.
- **Grafana**: data source points to `http://prometheus:9090`. Service exposed on NodePort `30080`.

**Verification**

- The Prometheus Targets page showed one healthy target for each of the three jobs (`kube-state-metrics`, `node-exporter`, `kubelet-cadvisor`).
- Grafana Explore returned `up = 1` for all three jobs.
- Prometheus returned working-set memory for the Java container:

  ```
  container_memory_working_set_bytes{namespace="default", container="javabenchmarkapp"}
  ```

## Task 3: Load generator

`load_generator.py` is written in Python using `asyncio` and `aiohttp`.

**Configuration (environment variables)**

| Variable | Description |
|----------|-------------|
| `TARGET` | Full endpoint URL, e.g. `http://javabenchmarkapp:8080/primecheck` |
| `FREQUENCY` | Request starts per second (finite, greater than 0, at most 100) |

**Behaviour**

- Schedules requests using the event loop's monotonic clock, so slow responses do not delay later starts.
- Limits simultaneous requests to 100 and counts any start skipped when all slots are busy.
- Uses a 10-second timeout. Requests that time out, return a non-2xx status or hit a client error count as failures.
- Reports the average response time (ms) for successful requests only.
- Prints results every 5 seconds and a final summary on shutdown.

**Build and run with Docker**

```bash
sudo docker build -t localhost:32000/load-generator:v1 .

sudo docker run --rm --network host \
  -e TARGET=http://localhost:30000/primecheck \
  -e FREQUENCY=1 \
  localhost:32000/load-generator:v1

sudo docker push localhost:32000/load-generator:v1
```

The Dockerfile uses `python:3.12-slim` and installs `aiohttp==3.12.15`.

**Tests**

1. **Java endpoint at 1 request/s**: 33 successes, 0 failures, 0 skipped starts, final average 240.1 ms.
2. **Deliberately slow server (15 s delay) at 1 request/s**: 0 successes, 18 timeouts, average not available.

## Task 4: Benchmarking

The load generator runs in the `default` namespace as a Deployment using `localhost:32000/load-generator:v1`, targeting the Java Service by its in-cluster name at 1 request per second.

```bash
kubectl apply -f load-generator.yaml
kubectl -n default logs deployment/load-generator --timestamps

# Stop the benchmark
kubectl -n default scale deployment/load-generator --replicas=0

# Repeat the benchmark
kubectl -n default scale deployment/load-generator --replicas=1
```

Two Grafana time-series panels (backed by Prometheus) show the `javabenchmarkapp` container in `default`:

- **CPU**: one-minute rate of CPU time, in cores.
- **Memory**: container working set, in MiB.

## Results

Observed over a five-minute window at 1 request per second:

| Metric | Observation |
|--------|-------------|
| Average response time | About 240 ms (load generator logs) |
| Failures | 0 |
| Java container CPU | Mostly near 0.24 cores |
| Java container memory | About 333 to 335 MiB (varied by roughly 2 MiB) |

## Environment notes and fixes

Two problems specific to the Apporto environment were resolved:

1. **Local registry storage**: the registry's original volume was bound to node `app000`, which was `NotReady`. I created a new 20 GiB `ReadWriteOnce` claim (`registry-claim-app007`, `microk8s-hostpath` StorageClass) and patched the registry Deployment to use it on node `app007`. The registry then returned HTTP 200 at `/v2/` on port 32000.
2. **cAdvisor scraping**: scraping through the Kubernetes API node proxy failed (timeout for `app000`, HTTP 400 "address not allowed" for `app007`). I configured Prometheus to connect directly to the kubelet on `app007` at `https://<node-ip>:10250/metrics/cadvisor`, verify the kubelet certificate (mounted from a ConfigMap) and authenticate with its ServiceAccount token. The ServiceAccount was granted `get` on `nodes/metrics`.

## Limitations

- The benchmark covers a single load level (1 request/s) with no idle baseline, so it does not show how the application scales.
- The cAdvisor configuration is specific to this VM and covers only the Ready node running the Java app.
- Prometheus data is not persistent (`emptyDir`).
- The latency figures in this README come from the load generator logs, not from Kubernetes-side latency metrics.
