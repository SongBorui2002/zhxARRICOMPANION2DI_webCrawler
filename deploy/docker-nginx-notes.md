# DI Companion Docker Deployment

This version does not modify your existing `nginx` gateway container on port `8081`.
It starts a dedicated static nginx container for the mirrored site and publishes it on host port `80`,
so you can access the site at `/DIcompanion/`.

## 1. Start the static site container

```bash
docker run -d \
  --name dicompanion-static \
  --restart always \
  -p 80:80 \
  -v /Users/sbr/Downloads/DIcompanion:/usr/share/nginx/html/DIcompanion:ro \
  -v /Users/sbr/Downloads/zhxARRICOMPANION2DI/deploy/nginx-di-companion.conf:/etc/nginx/conf.d/default.conf:ro \
  nginx:alpine
```

## 2. Access URL

```text
http://localhost/DIcompanion/
```

## 3. Stop and remove the container later if needed

```bash
docker stop dicompanion-static
docker rm dicompanion-static
```

## 4. If you want a different port

If host port `80` is not what you want, replace `80:80` in the `docker run` command, for example:

```bash
-p 8090:80
```
