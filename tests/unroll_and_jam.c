#include <stdio.h>

#define N 50

double sum[N], A[N][N];

void column_sums(int n) {
#pragma scop
  for (int i = 0; i < n; i++)
    for (int j = 0; j < n; j++)
      sum[j] += A[i][j];
#pragma endscop
}

int main() {
  for (int i = 0; i < N; i++)
    for (int j = 0; j < N; j++)
      A[i][j] = 1.0 / (i + j + 1);
  column_sums(N);
  for (int j = 0; j < N; j++)
    printf("%f\n", sum[j]);
  return 0;
}
