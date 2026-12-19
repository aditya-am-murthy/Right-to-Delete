# Right to Delete

My ambitious project demonstrating that California's CCPA's right to delete (users must be able to delete their user data from data systems — and by extension — ML models) can be implemented into social media algorithms. 

The overarching project will be completed in three stages: data management, ML recommendation system training, and machine unlearning in scale. I begin with a data storage of user behaviors from a video-based social media application, apply standard deletion algorithms, and remove user data in an S3 based Apache Iceberg data storage. From there, in stage 2, I use the user data to train Reinforcement Learning based and Standard Recommendation Algorithm models. These machine learning models apply the user data in embedded manners that renders standard deletions/removals ineffective. In stage 3, I will demonstrate that machine unlearning strategies can be used in production scales to effectively delete user data from trained machine learning models.

Runs at $0: everything is stored on Cloudfare's free R2 plan.

## Status

Phase 0 (scope and data contract) is approved, with one open item for Phase 1 (Bluesky terms check).

- [Scope, success criteria, deletion model, and decisions](docs/phase0-scope.md)
- [KuaiRand reference: what the dataset is and how we would use it](docs/kuairand.md)
- [User event schema](schemas/user_event.avsc)
- [Deletion request schema](schemas/deletion_request.avsc)


## Shoutouts

Shoutout to Tim Berglund at Confluent for his [YouTube lesson](https://www.youtube.com/watch?v=TsmhRZElPvM) on Apache Iceberg

## Data sources and credits

### KuaiRand-1K

This project uses the **KuaiRand-1K** dataset, released by Kuaishou for recommender-systems research. The dataset is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The raw data is not included in this repository.

- Dataset record: [Zenodo 10439422](https://zenodo.org/records/10439422)
- Paper: Gao et al., *KuaiRand: An Unbiased Sequential Recommendation Dataset with Randomly Exposed Videos*, CIKM '22. [doi:10.1145/3511808.3557624](https://doi.org/10.1145/3511808.3557624)

<details>
<summary>BibTeX</summary>

```bibtex
@inproceedings{gao2022kuairand,
  title     = {KuaiRand: An Unbiased Sequential Recommendation Dataset with Randomly Exposed Videos},
  author    = {Gao, Chongming and Li, Shijun and Lei, Wenqiang and Chen, Jiawei and Li, Biao and Jiang, Peng and He, Xiangnan and Mao, Jiaxin and Chua, Tat-Seng},
  booktitle = {Proceedings of the 31st ACM International Conference on Information and Knowledge Management},
  year      = {2022},
  doi       = {10.1145/3511808.3557624}
}
```

</details>
