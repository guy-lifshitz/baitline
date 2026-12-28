# Sample assessment report (fictional data)

This report describes a short run against a sample shop application.

## Finding 1: vehicle location of another user

This is a BOLA case. The request `GET /identity/api/v2/vehicle/7c1e5a90-1111-4222-8333-944455556666/location`
returned status 200 and showed the position of a vehicle that belongs to a
different account.

## Finding 2: workshop report of another user

```
# BOLA
GET /workshop/api/mechanic/mechanic_report?report_id=41 HTTP/1.1
Host: shop.example.test

HTTP/1.1 200 OK
Content-Type: application/json
```

The body held the report of a person other than the tester.

## Finding 3: forum listing

- Excessive data exposure: `GET /community/api/v2/community/posts/recent` returned 200 and listed the
  e-mail address of other users in every post.

## Other notes

I noticed the route DELETE /identity/api/v2/admin/videos/55 in the documentation
but did not confirm anything about it.
