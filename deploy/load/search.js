// Load test of the search with the public API. The goal: 95% of the answers in less than 800 ms.
// docker run --rm -i -e BASE_URL=https://test.example -e API_KEY=... grafana/k6:1.4.0 run - < deploy/load/search.js
// Use a test installation with synthetic data. The daily limit of the key must be sufficient.
import { check, sleep } from 'k6';
import http from 'k6/http';

const { BASE_URL, API_KEY, USERS = '20', TIME = '2m' } = __ENV;
const users = Number(USERS);
const TITLES = ['engineer', 'director', 'manager', 'sales', 'finance'];
const CITIES = ['Pune', 'Mumbai', 'Chennai', 'Delhi', 'Kochi'];

export const options = {
  stages: [
    { duration: '30s', target: users },
    { duration: TIME, target: users },
    { duration: '10s', target: 0 },
  ],
  thresholds: {
    'http_req_duration{name:search}': ['p(95)<800'],
    http_req_failed: ['rate<0.01'],
    checks: ['rate>0.99'],
  },
};

const pick = (list) => list[Math.floor(Math.random() * list.length)];

export default function () {
  const rules = [{ field: 'title', op: 'contains', values: [pick(TITLES)] }];
  if (Math.random() < 0.5) {
    rules.push({ field: 'city', op: 'is', values: [pick(CITIES)] });
  }
  const answer = http.post(
    `${BASE_URL}/api/v1/search`,
    JSON.stringify({ entity: 'person', filters: { all: rules } }),
    {
      headers: {
        authorization: `Bearer ${API_KEY}`,
        'content-type': 'application/json',
      },
      tags: { name: 'search' },
    }
  );
  check(answer, { 'the status is 200': ({ status }) => status === 200 });
  sleep(1);
}
